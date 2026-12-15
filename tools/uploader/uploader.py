import os
import sys
import time
import json
import shutil
import hashlib
import logging
import io
import re
import zlib
import warnings
from datetime import datetime, timedelta
from difflib import SequenceMatcher
from pathlib import Path

# requests 启动时自检依赖版本（urllib3/chardet）发的提示性告警，不影响功能；
# 必须在引入 requests 的库（qcloud_cos/tencentcloud）之前按消息过滤（此时拿不到告警类本身）
warnings.filterwarnings("ignore", message=".*doesn't match a supported version.*")

from PIL import Image
from qcloud_cos import CosConfig
from qcloud_cos import CosS3Client
from tencentcloud.common import credential
from tencentcloud.scf.v20180416 import scf_client, models

# ── pHash 近重复门（2026-11-12，方案沿用 tdl_downloader_v2.py 11-04 验证过的实现）──
# md5 只抓字节级重复，重压缩/缩放/加水印的同梗图（跨来源：QQ/煎蛋/tdl 互转）照样进库。
# 本门在 md5 双重查重（本地+服务端）之后、COS 上传之前比对感知哈希：汉明距离
# ≤ PHASH_THRESHOLD 判近重复，移入隔离区（不删可回捞）。缓存独立于 downloader
# 的 cache/phash_cache.json——两进程可能并发运行，各自独立文件互不写冲突。
PHASH_THRESHOLD = 8
PHASH_WINDOW_HOURS = 72  # 比 downloader 的 48h 稍宽：进库前最后一道门，覆盖跨来源流行期
PHASH_CACHE_FILE = Path(__file__).parent / 'cache' / 'phash_cache.json'

# ── OCR 文案门（2026-11-18）：pHash 只看画面，同一个梗换底图它看不见。
# RapidOCR 提取图上文字 → 归一化取前 N 字为指纹 → 与近 7 天上传的文案比对；
# 前缀一致且全文相似度达标才判重复（连载同前缀不同正文不误伤）。
TEXT_WINDOW_HOURS = 168
TEXT_FINGERPRINT_LEN = 16
TEXT_SIMILARITY_MIN = 0.6
# 确认环节补充判据：最长公共连续块 ≥N 字也算重复。ratio() 是全长对称指标，
# 「同核心文案 + 大量附加噪声」（裁切/长截图带 UI、作者名、简介）会把 ratio
# 稀释到阈值下漏放——12-11 实锤：28 字标题逐字一致、ratio 仅 37% 被放行。
# 18 > 煎蛋徽章水印「煎蛋社区活动社区共建者徽章专属徽…」(~17 字) 避开 boilerplate；
# 仍要求归一化重合度 ≥0.5，连载同开头不同正文（重合度低）不误伤。
TEXT_MIN_COMMON_CHARS = 18
# LCB 判据的最低包含度：公共 shingle 按较短一侧归一（对称，与到达顺序无关）。
# 0.5 挡住「连载同开头异正文」（共享段占双方全文比例低）；副作用是「短文案
# 完整包含于长文案」会命中——这正是裁切重复的形状，属期望行为。
TEXT_COMMON_OVERLAP_MIN = 0.5
TEXT_CACHE_FILE = Path(__file__).parent / 'cache' / 'text_cache.json'
# 隔离区必须在全部 watch_folders 之外：uploader os.walk 递归扫描，放里面会被捞走重传
UPLOAD_DUPLICATES_DIR = r"C:\Users\w\Downloads\upload_duplicates"


def _load_phash_cache():
    """载入指纹库并按滚动窗口裁剪：只留近 PHASH_WINDOW_HOURS 的指纹，流行期外的
    重复按衰减模型放弃（同 downloader 语义）。脏记录丢弃，损坏缓存重建空库。"""
    if not PHASH_CACHE_FILE.exists():
        return {}
    try:
        with open(PHASH_CACHE_FILE, 'r', encoding='utf-8') as f:
            raw = json.load(f)
    except Exception:
        print("[pHash门] ⚠ 指纹缓存损坏，重建空库")
        return {}
    cutoff = datetime.now() - timedelta(hours=PHASH_WINDOW_HOURS)
    cache = {}
    for h, v in raw.items():
        if not isinstance(v, dict) or not isinstance(v.get('time'), str):
            continue
        try:
            if datetime.fromisoformat(v['time']) >= cutoff:
                cache[h] = v
        except ValueError:
            continue
    return cache


def _save_phash_cache(cache):
    PHASH_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(PHASH_CACHE_FILE, 'w', encoding='utf-8') as f:
        json.dump(cache, f, ensure_ascii=False)


def _phash_of(file_path):
    """感知哈希（64bit int）；imagehash 缺失或解码失败返 None → 门放行（fail-open）"""
    try:
        import imagehash
        with Image.open(file_path) as im:
            return int(str(imagehash.phash(im)), 16)
    except Exception:
        return None


def _phash_match(ph, phash_ints):
    """线性扫描全库最近邻，返 (hash_hex, dist, 是否≤PHASH_THRESHOLD) 或 None（库空）。
    距离始终返回——放行时的最近距离进日志，供 dedup_audit 校准阈值。
    库容=72h 上传量（几百条），逐张比对成本可忽略。"""
    best = None
    for h, v in phash_ints:
        d = (ph ^ v).bit_count()
        if best is None or d < best[1]:
            best = (h, d)
    if best is None:
        return None
    return best[0], best[1], best[1] <= PHASH_THRESHOLD


def _normalize_text(s):
    """归一化：去空白/标点（保留中英数字），lower——同梗不同排版归到同一指纹"""
    return re.sub(r'[^\w]+', '', s).lower()


def _shingle_hashes(text):
    """文案 3-gram 稳定签名（字符级）：crc32 进程间一致（内建 hash 有随机种子不能落盘比对）。
    截 200 字与缓存口径一致。返回 set；不足 3 字返回空集。"""
    t = text[:200]
    if len(t) < 3:
        return set()
    return {zlib.crc32(t[i:i + 3].encode('utf-8')) & 0xFFFFFFFF for i in range(len(t) - 2)}


def _load_text_cache():
    """载入文案指纹库并按滚动窗口裁剪（同 _load_phash_cache 语义）。脏记录丢弃，损坏重建空库。"""
    if not TEXT_CACHE_FILE.exists():
        return {}
    try:
        with open(TEXT_CACHE_FILE, 'r', encoding='utf-8') as f:
            raw = json.load(f)
    except Exception:
        print("[文本门] ⚠ 指纹缓存损坏，重建空库")
        return {}
    cutoff = datetime.now() - timedelta(hours=TEXT_WINDOW_HOURS)
    cache = {}
    for k, v in raw.items():
        if not isinstance(v, dict) or not isinstance(v.get('time'), str):
            continue
        try:
            if datetime.fromisoformat(v['time']) >= cutoff:
                cache[k] = v
        except ValueError:
            continue
    return cache


def _save_text_cache(cache):
    TEXT_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(TEXT_CACHE_FILE, 'w', encoding='utf-8') as f:
        json.dump(cache, f, ensure_ascii=False)


_ocr_engine = None  # 懒加载单例；False=不可用（rapidocr 未安装/初始化失败），只试一次


def _get_ocr_engine():
    global _ocr_engine
    if _ocr_engine is None:
        try:
            from rapidocr_onnxruntime import RapidOCR
            _ocr_engine = RapidOCR()
        except Exception:
            _ocr_engine = False
    return _ocr_engine or None


def _ocr_text(engine, file_path):
    """提取图上文字 → (归一化全文, 前缀指纹)。无文字/识别失败返 None（调用方按跳过计）。"""
    try:
        result, _ = engine(str(file_path))
    except Exception:
        return None
    if not result:
        return None
    text = _normalize_text(''.join(item[1] for item in result))
    if len(text) < 4:
        return None
    return text, text[:TEXT_FINGERPRINT_LEN]


class ImageUploader:
    def __init__(self, config):
        self.config = config
        self.env_id = config['env_id']
        # autoUpload 云函数的上传管道令牌（云端 config.uploaderToken；未配置=管道被拒，fail-safe）
        self.uploader_token = config.get('uploader_token', '')
        self.developer_openid = config['developer_openid']
        self.md5_cache_file = Path(__file__).parent / 'cache' / 'md5_cache.json'
        self.md5_cache = self.load_md5_cache()
        # pHash 指纹库：批起跑时窗口裁剪一次，批末统一落盘
        self.phash_cache = _load_phash_cache()
        self.phash_ints = [(h, int(h, 16)) for h in self.phash_cache]
        # OCR 文案指纹库：同模式（起跑裁剪、批末落盘），key=md5
        self.text_cache = _load_text_cache()
        # 文案 3-gram 倒排索引：批起跑时从缓存全文重建一次（2000 条 <0.5s），
        # 批内新入账即插即比。2026-12-10 替换前缀精确匹配——前缀脆（OCR 一字之差/
        # 排版变化就 miss，上线以来文案命中 0），召回由 difflib≥0.6 确认兜底
        self._text_index, self._text_shingle_len = self._build_text_index()
        # 门观测计数：summary 后打一行观测（不进 GUI 正则），详情见 upload.log
        self._phash_gate_hit = 0
        self._phash_gate_skipped = 0
        self._text_gate_hit = 0
        self._text_gate_skipped = 0
        self.setup_logging()
        self.setup_cos_client()
        
    def setup_logging(self):
        log_dir = Path(__file__).parent / 'logs'
        log_dir.mkdir(parents=True, exist_ok=True)
        
        file_handler = logging.FileHandler(log_dir / 'upload.log', encoding='utf-8')
        file_handler.setLevel(logging.INFO)
        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setLevel(logging.WARNING)  # 控制台只出 WARNING/ERROR，逐张明细只在 upload.log
        logging.basicConfig(
            level=logging.INFO,
            format='%(asctime)s - %(levelname)s - %(message)s',
            handlers=[file_handler, console_handler]
        )
        # 屏蔽 qcloud_cos / tencentcloud SDK 的 INFO 噪音（如 "put object, url=..."）
        for noisy in ('qcloud_cos', 'tencentcloud'):
            logging.getLogger(noisy).setLevel(logging.WARNING)
        self.logger = logging.getLogger(__name__)
    
    def setup_cos_client(self):
        cos_config = self.config.get('cos', {})
        self.bucket = cos_config.get('bucket', '')
        self.region = cos_config.get('region', 'ap-shanghai')
        
        self.secret_id = os.environ.get('TENCENT_SECRET_ID') or cos_config.get('secret_id', '')
        self.secret_key = os.environ.get('TENCENT_SECRET_KEY') or cos_config.get('secret_key', '')
        
        if self.secret_id and self.secret_key:
            cos_conf = CosConfig(
                Region=self.region,
                SecretId=self.secret_id,
                SecretKey=self.secret_key
            )
            self.cos_client = CosS3Client(cos_conf)
            self.logger.info("COS 客户端初始化成功")

            scf_cred = credential.Credential(self.secret_id, self.secret_key)
            self.scf_client = scf_client.ScfClient(scf_cred, self.region)
        else:
            self.cos_client = None
            self.scf_client = None
            self.logger.warning("未配置 COS 密钥，请设置环境变量 TENCENT_SECRET_ID 和 TENCENT_SECRET_KEY")
            self.logger.warning("或在 config.json 中配置 secret_id 和 secret_key")
        
    def load_md5_cache(self):
        if self.md5_cache_file.exists():
            try:
                with open(self.md5_cache_file, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except:
                return {}
        return {}
    
    def save_md5_cache(self):
        self.md5_cache_file.parent.mkdir(parents=True, exist_ok=True)
        with open(self.md5_cache_file, 'w', encoding='utf-8') as f:
            json.dump(self.md5_cache, f, ensure_ascii=False, indent=2)

    def purge_old_cache_entries(self):
        """每月清理台账：只保留本月上传记录，上个月及更早在每次运行开始时清掉。

        台账只用于本地防重复上传（delete_after_upload=true，本地文件不留存），
        清掉后即使旧图重新出现，也有服务端 checkMd5 + DB 查重兜底，不会重复入库。
        """
        now_prefix = datetime.now().strftime('%Y-%m')
        old = [md5 for md5, info in self.md5_cache.items()
               if not isinstance(info, dict) or str(info.get('upload_time', ''))[:7] != now_prefix]
        if not old:
            return
        for md5 in old:
            del self.md5_cache[md5]
        self.save_md5_cache()
        self.logger.warning(f"UPLOAD_CACHE_PURGE 清理上月及更早台账 {len(old)} 条，保留本月 {len(self.md5_cache)} 条")

    def save_phash_cache(self):
        _save_phash_cache(self.phash_cache)

    def save_text_cache(self):
        _save_text_cache(self.text_cache)

    def _build_text_index(self):
        """文案 3-gram 倒排索引：shingle_hash -> [md5...]；附带各条 shingle 数
        （重合度按候选自身长度归一，长文案天然 shingle 多不能按绝对数选候选）。"""
        index, lens = {}, {}
        for key, v in self.text_cache.items():
            if not isinstance(v, dict) or not v.get('text'):
                continue
            sh = _shingle_hashes(v['text'])
            if not sh:
                continue
            lens[key] = len(sh)
            for h in sh:
                index.setdefault(h, []).append(key)
        return index, lens

    def _quarantine(self, file_path):
        """隔离疑似重复图（pHash/文本门共用）：移入 UPLOAD_DUPLICATES_DIR。
        失败（目标占用等）退而删除原图防每轮重扫；删不动返 'skipped'。"""
        name = Path(file_path).name
        try:
            os.makedirs(UPLOAD_DUPLICATES_DIR, exist_ok=True)
            shutil.move(file_path, os.path.join(UPLOAD_DUPLICATES_DIR, name))
        except (OSError, shutil.Error) as e:
            self.logger.error(f"隔离移动失败: {e}，尝试直接删除")
            try:
                os.remove(file_path)
            except OSError as e2:
                self.logger.error(f"删除也失败，本图跳过: {e2}")
                return 'skipped'
        return 'ok'

    def _source_of(self, file_path):
        """source=所在 watch 目录的 description，用于命中归因"""
        for folder in self.config.get('watch_folders', []):
            if folder.get('enabled') and str(file_path).startswith(folder.get('path', '')):
                return folder.get('description', '')
        return ''

    def phash_gate(self, file_path):
        """近重复门：True=命中并已隔离/删除（调用方按 duplicate 处理）；'skipped'=隔离失败；
        False=放行。fail-open：算不出指纹（imagehash 缺失/解码失败）时放行上传，绝不因门断粮。"""
        ph = _phash_of(file_path)
        if ph is None:
            self._phash_gate_skipped += 1
            if self._phash_gate_skipped == 1:
                self.logger.warning("pHash 指纹计算失败（imagehash 缺失或图片解码失败），同类图跳过比对直传")
            return False
        match = _phash_match(ph, self.phash_ints)
        name = Path(file_path).name
        if match and match[2]:
            h, d, _ = match
            src = self.phash_cache.get(h, {})
            self._phash_gate_hit += 1
            self.logger.warning(
                f"[pHash门] 近重复(距离{d}≤{PHASH_THRESHOLD})，隔离不上传: {name} "
                f"← 库内 {src.get('source', '?')}/{src.get('file', '?')}"
            )
            if self._quarantine(file_path) == 'skipped':
                return 'skipped'
            return True
        # 放行：最近距离进日志（dedup_audit 据此校准阈值——擦边对多了就该提阈值）
        if match:
            self.logger.info(f"[pHash门] 放行 {name}（最近距离{match[1]}>{PHASH_THRESHOLD}）")
        else:
            self.logger.info(f"[pHash门] 放行 {name}（指纹库空）")
        # 新图：指纹入库
        self.phash_cache[f"{ph:016x}"] = {
            'file': name, 'source': self._source_of(file_path), 'time': datetime.now().isoformat()
        }
        self.phash_ints.append((f"{ph:016x}", ph))
        return False

    def text_gate(self, file_path, md5):
        """文案重复门：True=命中并已隔离；'skipped'=隔离失败；False=放行。
        pHash 的盲区——同一个梗换底图，画面距离远但文案相同。
        fail-open：rapidocr 缺失/识别失败/无有效文字一律放行，绝不因门断粮。"""
        name = Path(file_path).name
        engine = _get_ocr_engine()
        if engine is None:
            self._text_gate_skipped += 1
            if self._text_gate_skipped == 1:
                self.logger.warning("OCR 文案门不可用（rapidocr 未安装或初始化失败），文案查重跳过直传")
            return False
        ocr = _ocr_text(engine, file_path)
        if ocr is None:
            # 无文字纯图/识别失败——pHash 的管辖范围，静默放行（计数进观测行）
            self._text_gate_skipped += 1
            return False
        text, prefix = ocr
        # 3-gram 倒排索引预筛：取归一化重合度最高的 top3 候选，difflib 确认
        # （全文两两比对 1800+ 条要秒级/张，预筛后毫秒级；前缀精确匹配已废弃）
        sh = _shingle_hashes(text)
        best = None  # (ratio, lcb, entry)
        if sh:
            overlap = {}
            for h in sh:
                for key in self._text_index.get(h, ()):
                    overlap[key] = overlap.get(key, 0) + 1
            cands = sorted(
                overlap,
                key=lambda k: overlap[k] / max(1, self._text_shingle_len.get(k, 1)),
                reverse=True,
            )[:3]
            for key in cands:
                v = self.text_cache.get(key)
                if not isinstance(v, dict) or not v.get('text'):
                    continue
                a = text[:200]
                sm = SequenceMatcher(None, a, v['text'])
                ratio = sm.ratio()
                # 最长公共连续块：ratio 被「同文案+附加噪声」长度稀释时靠它兜底
                lcb = sm.find_longest_match(0, len(a), 0, len(v['text'])).size
                # 包含度按较短一侧归一：短裁切版先/后到都能命中，与到达顺序无关
                overlap_norm = overlap[key] / max(1, min(len(sh), self._text_shingle_len.get(key, 1)))
                hit = ratio >= TEXT_SIMILARITY_MIN or (
                    lcb >= TEXT_MIN_COMMON_CHARS
                    and overlap_norm >= TEXT_COMMON_OVERLAP_MIN
                )
                if hit and (best is None or ratio > best[0]):
                    best = (ratio, lcb, v)
        if best:
            ratio, lcb, src = best
            self._text_gate_hit += 1
            self.logger.warning(
                f"[文本门] 文案重复(相似度{ratio:.0%}|公共块{lcb}字)，隔离不上传: {name} "
                f"← 库内 {src.get('source', '?')}/{src.get('file', '?')} 文案:「{text[:20]}」"
            )
            if self._quarantine(file_path) == 'skipped':
                return 'skipped'
            return True
        # 放行：文案指纹入库（key=md5，与 md5 台账天然对齐；text 截 200 字控缓存体积）
        self.text_cache[md5] = {
            'prefix': prefix, 'text': text[:200], 'file': name,
            'source': self._source_of(file_path), 'time': datetime.now().isoformat()
        }
        # 即插即比：新文案的 shingle 立即进倒排索引（下张图就能比到）
        sh_new = _shingle_hashes(text)
        if sh_new:
            self._text_shingle_len[md5] = len(sh_new)
            for h in sh_new:
                self._text_index.setdefault(h, []).append(md5)
        self.logger.info(f"[文本门] 放行 {name} 文案:「{text[:20]}」")
        return False
    
    def is_image(self, file_path):
        ext = Path(file_path).suffix.lower().lstrip('.')
        return ext in self.config['file_types']

    def compress_to_jpeg(self, file_path, quality=85):
        """PNG/BMP等透明图转JPEG压缩"""
        try:
            img = Image.open(file_path)
            if img.mode in ('RGBA', 'LA', 'P'):
                background = Image.new('RGB', img.size, (255, 255, 255))
                if img.mode == 'P':
                    img = img.convert('RGBA')
                background.paste(img, mask=img.split()[-1] if img.mode == 'RGBA' else None)
                img = background
            elif img.mode != 'RGB':
                img = img.convert('RGB')

            output = io.BytesIO()
            img.save(output, format='JPEG', quality=quality, optimize=True)
            return output.getvalue()
        except Exception as e:
            self.logger.error(f"图片压缩失败 {file_path}: {e}")
            return None

    def calculate_md5(self, file_path):
        hash_md5 = hashlib.md5()
        with open(file_path, 'rb') as f:
            for chunk in iter(lambda: f.read(4096), b""):
                hash_md5.update(chunk)
        return hash_md5.hexdigest()
    
    def upload_image(self, file_path):
        """返回结果状态: uploaded(新增) / duplicate(重复) / skipped(跳过) / failed(失败)"""
        max_retries = self.config.get('max_retry', 3)
        retry_delay = 2
        
        for attempt in range(max_retries):
            try:
                if not os.path.exists(file_path):
                    if attempt < max_retries - 1:
                        self.logger.warning(f"文件不存在，{retry_delay}秒后重试 ({attempt + 1}/{max_retries}): {file_path}")
                        time.sleep(retry_delay)
                        continue
                    else:
                        self.logger.warning(f"文件不存在，跳过: {file_path}")
                        return 'skipped'

                if not os.path.isfile(file_path):
                    if attempt < max_retries - 1:
                        self.logger.warning(f"不是有效文件，{retry_delay}秒后重试 ({attempt + 1}/{max_retries}): {file_path}")
                        time.sleep(retry_delay)
                        continue
                    else:
                        self.logger.warning(f"不是有效文件，跳过: {file_path}")
                        return 'skipped'
                
                try:
                    with open(file_path, 'rb') as f:
                        f.read(1)
                except IOError as e:
                    if attempt < max_retries - 1:
                        self.logger.warning(f"文件被占用，{retry_delay}秒后重试 ({attempt + 1}/{max_retries}): {file_path}")
                        time.sleep(retry_delay)
                        continue
                    else:
                        self.logger.warning(f"文件被占用或无法访问，跳过: {file_path} - {e}")
                        return 'skipped'

            except Exception as outer_e:
                if attempt < max_retries - 1:
                    self.logger.warning(f"发生错误，{retry_delay}秒后重试 ({attempt + 1}/{max_retries}): {outer_e}")
                    time.sleep(retry_delay)
                    continue
                else:
                    self.logger.error(f"处理图片失败 {file_path}: {str(outer_e)}")
                    return 'failed'
            
            md5 = self.calculate_md5(file_path)

            if md5 in self.md5_cache:
                self.logger.info(f"重复图片，删除本地文件: {file_path}")
                try:
                    os.remove(file_path)
                except Exception as e:
                    self.logger.error(f"删除重复图片失败: {e}")
                return 'duplicate'

            # 传 COS 前先服务端查重，避免重复图在 COS 落对象、再被 COS 触发器写成重复待审记录
            check = self.check_md5_on_server(md5)
            if check['duplicate']:
                reason = '黑名单' if check['blacklisted'] else '重复'
                self.logger.info(f"{reason}图片(服务端)，删除本地文件: {file_path}")
                self.md5_cache[md5] = {
                    'file_id': None,
                    'upload_time': datetime.now().isoformat(),
                    'file_path': file_path
                }
                self.save_md5_cache()
                try:
                    os.remove(file_path)
                except Exception as e:
                    self.logger.error(f"删除{reason}图片失败: {e}")
                return 'duplicate'

            # pHash 近重复门：md5 双重查重抓不住的重压缩/缩放同梗图在这里拦下。
            # 命中折进 duplicate 统计（summary 行格式不动，GUI 正则依赖它）。
            # 'skipped'=隔离失败（真值陷阱：不能像旧版那样直接 return 'duplicate'）
            gate = self.phash_gate(file_path)
            if gate:
                return gate if gate == 'skipped' else 'duplicate'

            # OCR 文案门：画面不同但文案相同的重复（pHash 盲区），命中同样折进 duplicate
            gate = self.text_gate(file_path, md5)
            if gate:
                return gate if gate == 'skipped' else 'duplicate'

            file_ext = Path(file_path).suffix.lower()
            needs_compress = file_ext in ['.png', '.bmp', '.webp', '.tiff']
            now = datetime.now()
            year_month = f"{now.year}-{str(now.month).zfill(2)}"
            timestamp = int(now.timestamp() * 1000)

            if needs_compress:
                file_content = self.compress_to_jpeg(file_path)
                if not file_content:
                    self.logger.error(f"图片压缩失败，跳过: {file_path}")
                    return 'failed'
                cloud_filename = f"{timestamp}_{Path(file_path).stem}.jpg"
            else:
                with open(file_path, 'rb') as f:
                    file_content = f.read()
                cloud_filename = f"{timestamp}_{Path(file_path).name}"

            cloud_path = f"memes/{year_month}/{cloud_filename}"

            upload_result = self.upload_to_cos(cloud_path, file_content)

            if not upload_result['success']:
                self.logger.error(f"上传失败: {upload_result.get('message', '未知错误')} - {file_path}")
                return 'failed'

            file_id = upload_result['file_id']

            db_result = self.write_to_database(file_id, md5)

            if db_result['success']:
                self.md5_cache[md5] = {
                    'file_id': file_id,
                    'upload_time': now.isoformat(),
                    'file_path': file_path
                }
                self.save_md5_cache()
                self.logger.info(f"✓ {Path(file_path).name}")

                delete_after_upload = self.config.get('delete_after_upload', False)
                if delete_after_upload:
                    try:
                        os.remove(file_path)
                    except Exception as e:
                        self.logger.error(f"清理本地文件失败: {e}")
                return 'uploaded'
            else:
                fail_msg = db_result.get('message', '未知错误')
                # 云端 pHash 门命中（多为 QQ 收图管道先入库的同图，本地指纹库看不到）
                cloud_dup = bool(db_result.get('duplicate'))
                if cloud_dup or '已存在' in fail_msg or '永久拒绝' in fail_msg:
                    if cloud_dup:
                        # 与本地门同语义：隔离可回捞，不直接删
                        self.logger.warning(f"[pHash门] 云端近重复，隔离不上传: {Path(file_path).name}（{fail_msg}）")
                    else:
                        # 服务端查重兜底（checkMd5 之后才被其他通道抢先入库的竞态）：同样删文件+记缓存，防止下轮重复撞
                        self.logger.info(f"重复图片(服务端拒绝)，删除本地文件: {file_path}")
                    # 服务端已确认无记录引用该内容，桶里刚传的那份是孤儿，同步清掉防堆积
                    try:
                        if self.cos_client and self.bucket:
                            self.cos_client.delete_object(Bucket=self.bucket, Key=cloud_path)
                    except Exception as e:
                        self.logger.warning(f"清理COS孤儿文件失败(留给定期清扫): {cloud_path} - {e}")
                    self.md5_cache[md5] = {
                        'file_id': None,
                        'upload_time': now.isoformat(),
                        'file_path': file_path
                    }
                    self.save_md5_cache()
                    if cloud_dup:
                        # 隔离失败也无妨：md5 已入缓存，下轮不会重传
                        self._quarantine(file_path)
                    else:
                        try:
                            os.remove(file_path)
                        except Exception as e:
                            self.logger.error(f"删除重复图片失败: {e}")
                    return 'duplicate'
                else:
                    self.logger.error(f"数据库写入失败: {fail_msg} - {file_path}")
                    return 'failed'

        self.logger.error(f"达到最大重试次数，上传失败: {file_path}")
        return 'failed'
    
    def upload_to_cos(self, cloud_path, file_content):
        try:
            if self.cos_client and self.bucket:
                response = self.cos_client.put_object(
                    Bucket=self.bucket,
                    Body=file_content,
                    Key=cloud_path
                )
                
                file_id = f"cloud://{self.env_id}.{self.bucket}/{cloud_path}"
                
                return {
                    'success': True,
                    'file_id': file_id
                }
            else:
                file_id = f"cloud://{self.env_id}.simulated/{cloud_path}"
                return {
                    'success': True,
                    'file_id': file_id
                }
        except Exception as e:
            return {
                'success': False,
                'message': str(e)
            }
    
    def write_to_database(self, file_id, md5):
        now = datetime.now()
        today = now.strftime('%Y-%m-%d')
        year_month = f"{now.year}-{str(now.month).zfill(2)}"
        month = now.month

        event_data = {
            'action': 'addImage',
            'uploaderToken': self.uploader_token,
            # adminOpenid：迁移期令牌未配置时走旧 developer 白名单通道（令牌设好后自动弃用）
            'adminOpenid': self.developer_openid,
            'fileID': file_id,
            'md5': md5,
            'date': today,
            'yearMonth': year_month,
            'month': month
        }

        req = models.InvokeRequest()
        req.FunctionName = 'autoUpload'
        req.Namespace = self.env_id
        req.ClientContext = json.dumps(event_data, ensure_ascii=False)

        # 瞬时抖动（函数超时/网络抖）自动重试 2 次自愈；业务性失败（已存在/永久拒绝）不重试
        delays = (2, 5)
        result = {'success': False, 'message': '未知错误'}
        for attempt in range(3):
            if attempt:
                time.sleep(delays[attempt - 1])
            try:
                resp = self.scf_client.Invoke(req)
                raw = resp.Result.RetMsg
            except Exception as e:
                result = {'success': False, 'message': str(e)}
                self.logger.warning(f"云函数调用异常(第{attempt + 1}次): {e}")
                continue

            ret_msg = None
            try:
                ret_msg = json.loads(raw)
            except (TypeError, ValueError):
                pass

            if isinstance(ret_msg, dict) and ret_msg.get('success'):
                return {'success': True}

            msg = ''
            if isinstance(ret_msg, dict):
                msg = ret_msg.get('msg') or ret_msg.get('message') or ret_msg.get('errorMessage') or ''
            if not msg:
                # 平台层失败（未捕获异常/超时/OOM）没有 msg/message 字段，把原文打进日志便于定位
                msg = f'未知错误 RetMsg={str(raw)[:300]}'
            # 云端 pHash 门的结构化拒绝（duplicate:true）：业务性重复不是故障，不重试、不进 ERROR
            if isinstance(ret_msg, dict) and ret_msg.get('duplicate'):
                return {'success': False, 'duplicate': True, 'message': msg}
            result = {'success': False, 'message': msg}
            self.logger.error(f"云函数调用失败(第{attempt + 1}次): {msg}")
            if '已存在' in msg or '永久拒绝' in msg:
                break
        return result

    def check_md5_on_server(self, md5):
        """上传前服务端查重。返回 {'duplicate', 'blacklisted'}；查询本身失败则放行，由 addImage 阶段兜底。"""
        try:
            event_data = {
                'action': 'checkMd5',
                'uploaderToken': self.uploader_token,
                'adminOpenid': self.developer_openid,
                'md5': md5,
            }

            req = models.InvokeRequest()
            req.FunctionName = 'autoUpload'
            req.Namespace = self.env_id
            req.ClientContext = json.dumps(event_data, ensure_ascii=False)

            resp = self.scf_client.Invoke(req)
            raw = resp.Result.RetMsg
            ret_msg = None
            try:
                ret_msg = json.loads(raw)
            except (TypeError, ValueError):
                pass

            if not (isinstance(ret_msg, dict) and ret_msg.get('success')):
                msg = ''
                if isinstance(ret_msg, dict):
                    msg = ret_msg.get('message') or ret_msg.get('errorMessage') or ''
                if not msg:
                    msg = f'未知错误 RetMsg={str(raw)[:300]}'
                self.logger.warning(f"服务端查重调用失败，按正常流程继续: {msg}")
                return {'duplicate': False, 'blacklisted': False}

            return {
                'duplicate': bool(ret_msg.get('exists') or ret_msg.get('blacklisted')),
                'blacklisted': bool(ret_msg.get('blacklisted'))
            }
        except Exception as e:
            self.logger.warning(f"服务端查重异常，按正常流程继续: {str(e)}")
            return {'duplicate': False, 'blacklisted': False}

# ── 单实例锁（2026-12-15）：下载器频道间歇自动上传 + GUI 手动上传可能并发。
# 双实例同扫同传时云端 md5 门能兜住重复入库，但本地 md5/phash/text 缓存各自
# save 互相覆盖（后写赢），丢的条目下轮重传白耗配额。语义同下载器 downloader.lock：
# O_EXCL 原子建锁 + PID 存活检查（STILL_ACTIVE），崩溃残留自动接管。
UPLOADER_LOCK_FILE = Path(__file__).parent / 'cache' / 'uploader.lock'


def _pid_alive(pid):
    """Windows 进程存活检查：只 OpenProcess 不够（GUI 握着子进程句柄时进程对象
    残留照样成功），必须 GetExitCodeProcess 验 STILL_ACTIVE(259/0x103)。
    同 tdl_downloader_v2._pid_alive 实现。"""
    if pid <= 0:
        return False
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        kernel32.CloseHandle(handle)
        if not ok:
            return True  # 退出码查不到：宁可当活着，宁可不进也不误杀对方
        return code.value == 0x103
    except Exception:
        return True  # 检查不了就当活着，宁可不进也不误杀对方


def acquire_upload_lock():
    """抢锁成功 True（写本 PID）；已有活实例 False（调用方直接退出，不算失败）。"""
    UPLOADER_LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(UPLOADER_LOCK_FILE, 'x', encoding='utf-8') as f:
            f.write(str(os.getpid()))
    except FileExistsError:
        try:
            old_pid = int(UPLOADER_LOCK_FILE.read_text(encoding='utf-8').strip() or 0)
        except (ValueError, OSError):
            old_pid = 0
        if _pid_alive(old_pid):
            print(f"[上传锁] 另一上传实例正在运行（PID {old_pid}），本轮退出；下个间歇/下次手动再试")
            return False
        print(f"[上传锁] 锁里 PID {old_pid} 已不存在（上次崩溃残留），接管继续")
        # 崩溃残留：删旧锁后原子重建；重建失败（同时刻另一接管者抢先）按活实例退出
        try:
            UPLOADER_LOCK_FILE.unlink()
        except OSError:
            return False
        return acquire_upload_lock()
    return True


def release_upload_lock():
    try:
        if UPLOADER_LOCK_FILE.read_text(encoding='utf-8').strip() == str(os.getpid()):
            UPLOADER_LOCK_FILE.unlink()
    except OSError:
        pass  # 已被别的实例接管/删掉：不动


def main():
    config_file = Path(__file__).parent / 'config.json'
    
    if not config_file.exists():
        print("错误: 配置文件 config.json 不存在")
        input("按回车键退出...")
        return
    
    try:
        with open(config_file, 'r', encoding='utf-8') as f:
            config = json.load(f)
    except Exception as e:
        print(f"错误: 读取配置文件失败 - {e}")
        input("按回车键退出...")
        return
    
    print("="*50)
    print("自动上传工具启动中...")
    print("="*50)
    print(f"环境 ID: {config['env_id']}")
    print(f"开发者 OpenID: {config['developer_openid']}")
    print()
    
    event_handler = ImageUploader(config)
    event_handler.purge_old_cache_entries()
    
    has_valid_folder = False
    for folder in config['watch_folders']:
        if folder['enabled']:
            watch_path = folder['path']
            print(f"检查文件夹: {watch_path}")
            if os.path.exists(watch_path):
                print(f"  ✓ 文件夹有效")
                has_valid_folder = True
            else:
                print(f"  ✗ 文件夹不存在")
    
    print()
    
    if not has_valid_folder:
        print("错误: 没有有效的文件夹")
        input("按回车键退出...")
        return
    
    print("="*50)
    print("扫描现有图片...")
    print("="*50)
    
    total_stats = {'uploaded': 0, 'duplicate': 0, 'skipped': 0, 'failed': 0}
    label = {'uploaded': '新增', 'duplicate': '重复', 'skipped': '跳过', 'failed': '失败'}

    for folder in config['watch_folders']:
        if folder['enabled']:
            watch_path = folder['path']
            if os.path.exists(watch_path):
                print(f"\n扫描文件夹: {watch_path}")
                folder_stats = dict.fromkeys(total_stats, 0)
                image_count = 0
                for root, dirs, files in os.walk(watch_path):
                    for file in files:
                        if event_handler.is_image(file):
                            file_path = os.path.join(root, file)
                            result = event_handler.upload_image(file_path) or 'skipped'
                            folder_stats[result] = folder_stats.get(result, 0) + 1
                            image_count += 1
                for k in folder_stats:
                    total_stats[k] += folder_stats[k]
                print(f"  共 {image_count} 张: " + ", ".join(f"{label[k]} {folder_stats[k]}" for k in ('uploaded', 'duplicate', 'skipped', 'failed')))

    print("\n" + "="*50)
    print("✓ 自动上传完成: " + ", ".join(f"{label[k]} {total_stats[k]}" for k in ('uploaded', 'duplicate', 'skipped', 'failed')))
    print("="*50)
    print()
    event_handler.save_phash_cache()
    event_handler.save_text_cache()
    # 门观测行：不带 ✓ 前缀/summary 关键词，不进 GUI 正则（✓ 规则和 summary 规则都不匹配）
    print(f"[去重门] pHash命中{event_handler._phash_gate_hit}/跳过{event_handler._phash_gate_skipped}, "
          f"文案命中{event_handler._text_gate_hit}/跳过{event_handler._text_gate_skipped}, 明细见 upload.log")

if __name__ == "__main__":
    if acquire_upload_lock():
        try:
            main()
        finally:
            release_upload_lock()
