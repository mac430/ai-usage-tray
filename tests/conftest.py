import os
import tempfile

# 測試永遠不碰使用者真正的資料夾：在載入任何模組之前就換成暫存資料夾
os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="aiusage-test-")
