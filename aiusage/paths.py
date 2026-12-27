"""資料夾位置（沿用實驗腳本的專用設定檔，不需要重新登入）。"""
import os
import threading
import time
from pathlib import Path

BASE_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "ai-usage-tray"
GEMINI_PROFILE_DIR = BASE_DIR / "gemini-profile"


def pause_file(key: str) -> Path:
    """登入流程進行中時，托盤暫停讀取（避免兩個 Chrome 搶同一個專用設定檔）。"""
    return BASE_DIR / f"pause-{key}"


# ── 多個程序共用的小檔案 ─────────────────────────────────────
# Windows 上對方剛好開著檔案時，改名或開啟會被拒絕（PermissionError），等一下再試就好。
def read_text(path: Path, tries: int = 6) -> str:
    for i in range(tries):
        try:
            return path.read_text(encoding="utf-8")
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(0.05)
    raise AssertionError("unreachable")


def write_text(path: Path, text: str, tries: int = 10) -> None:
    """先寫暫存檔再改名，別的程序不會讀到寫一半的內容。失敗丟 OSError，原本的檔案不受影響。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        for i in range(tries):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if i == tries - 1:
                    raise
                time.sleep(0.05)
    finally:
        tmp.unlink(missing_ok=True)
