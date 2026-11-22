"""部署云函数：打包目录(含 node_modules) → COS 中转 zip → SCF UpdateFunctionCode → 轮询就绪。

用法: python tools/deploy_function.py autoUpload
- 凭据与 uploader/cloud_stats 同源（tools/uploader/config.json 的 cos 段）。
- zip 自包含 node_modules：UpdateFunctionCode 会整体替换函数代码，云端安装的依赖会丢，
  必须打包时带上（本地 npm install 后再跑本脚本）。
- 部署完自动 Invoke 冒烟（checkMd5），打印结果。
"""
import json
import logging
import os
import sys
import time
import zipfile
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
FUNC_DIR = BASE / "cloudfunctions"
CONFIG_FILE = Path(__file__).parent / "uploader" / "config.json"
logging.getLogger("tencentcloud").setLevel(logging.CRITICAL)

config = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
cos_cfg = config.get("cos", {})
ENV_ID = config.get("env_id", "")
REGION = cos_cfg.get("region", "ap-shanghai")
BUCKET = cos_cfg.get("bucket", "")

from qcloud_cos import CosConfig, CosS3Client
from tencentcloud.common import credential
from tencentcloud.scf.v20180416 import scf_client, models

scf = scf_client.ScfClient(
    credential.Credential(cos_cfg.get("secret_id", ""), cos_cfg.get("secret_key", "")), REGION
)
cos = CosS3Client(
    CosConfig(
        Region=REGION,
        SecretId=cos_cfg.get("secret_id", ""),
        SecretKey=cos_cfg.get("secret_key", ""),
        Token=None,
        Scheme="https",
    )
)


def make_zip(func_name: str, dst: Path) -> None:
    root = FUNC_DIR / func_name
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(root.rglob("*")):
            rel = p.relative_to(root)
            if p.is_file() and "__pycache__" not in rel.parts and ".pyc" not in p.suffix:
                z.write(p, str(rel))


def restore_config(func_name: str) -> None:
    """UpdateFunctionCode 会清空环境变量并重置超时/内存——部署后必须恢复。
    约定：所有云函数需要 ENV_ID（运行环境）+ ADMIN_OPENIDS（迁移模式 developer 白名单）。"""
    req = models.UpdateFunctionConfigurationRequest()
    req.FunctionName = func_name
    req.Namespace = ENV_ID
    req.Timeout = 30
    req.MemorySize = 512
    v1, v2 = models.Variable(), models.Variable()
    v1.Key, v1.Value = "ENV_ID", ENV_ID
    v2.Key, v2.Value = "ADMIN_OPENIDS", config.get("developer_openid", "")
    env = models.Environment()
    env.Variables = [v1, v2]
    req.Environment = env
    scf.UpdateFunctionConfiguration(req)
    for _ in range(15):
        time.sleep(3)
        st = models.GetFunctionRequest()
        st.FunctionName = func_name
        st.Namespace = ENV_ID
        d = scf.GetFunction(st)
        if d.Status == "Active":
            print(f"配置已恢复: 环境变量 ENV_ID/ADMIN_OPENIDS, Timeout=30, Memory=512")
            return
    print("WARN: 配置恢复后 45s 未到 Active，请控制台确认")


def main() -> int:
    func_name = sys.argv[1] if len(sys.argv) > 1 else ""
    if not func_name or not (FUNC_DIR / func_name / "index.js").exists():
        print("用法: python tools/deploy_function.py <函数名>  （需存在 cloudfunctions/<名>/index.js）")
        return 1

    zip_path = Path(os.environ.get("TEMP", "/tmp")) / f"deploy_{func_name}.zip"
    make_zip(func_name, zip_path)
    size_mb = zip_path.stat().st_size / 1e6
    print(f"打包 {func_name}: {size_mb:.1f} MB ({zip_path})")

    cos_key = f"_deploy/{func_name}-{int(time.time())}.zip"
    cos.put_object(Bucket=BUCKET, Body=zip_path.read_bytes(), Key=cos_key)
    print(f"已传 COS: {cos_key}")

    req = models.UpdateFunctionCodeRequest()
    req.FunctionName = func_name
    req.Namespace = ENV_ID
    req.Handler = "index.main"
    # 优先 ZipFile base64 直传（CloudBase 环境的 COS 中转会被 assume role 卡住）；
    # ZipFile 限制 base64 后 ~55MB，本 zip 20.5MB 在限内
    import base64

    req.ZipFile = base64.b64encode(zip_path.read_bytes()).decode()
    try:
        scf.UpdateFunctionCode(req)
    except Exception as e:
        print(f"FAIL: UpdateFunctionCode(ZipFile) 失败: {e}")
        print("回退方案：云开发控制台 → 云函数 → autoUpload → 上传文件夹（勾选安装依赖）")
        cos.delete_object(Bucket=BUCKET, Key=cos_key)
        return 1

    # 轮询状态至 Active（Update 一般 10~60s）
    for i in range(30):
        time.sleep(4)
        st = models.GetFunctionRequest()
        st.FunctionName = func_name
        st.Namespace = ENV_ID
        detail = scf.GetFunction(st)
        status = detail.Status
        print(f"  [{i*4+4}s] Status={status}")
        if status == "Active":
            break
        if status in ("Failed", "UpdateFailed"):
            print("FAIL: 函数状态异常", detail.StatusReason or "")
            return 1
    else:
        print("FAIL: 60s 未到 Active")
        return 1

    restore_config(func_name)

    cos.delete_object(Bucket=BUCKET, Key=cos_key)
    zip_path.unlink()

    # 冒烟：checkMd5（迁移模式凭 developer openid 即可通）
    req2 = models.InvokeRequest()
    req2.FunctionName = func_name
    req2.Namespace = ENV_ID
    req2.ClientContext = json.dumps(
        {"action": "checkMd5", "md5": "0" * 32, "adminOpenid": config.get("developer_openid", "")},
        ensure_ascii=False,
    )
    ret = json.loads(scf.Invoke(req2).Result.RetMsg)
    print("冒烟 checkMd5:", ret)
    return 0 if ret.get("success") else 1


if __name__ == "__main__":
    sys.exit(main())
