"""Worker của V4.3: dùng lại worker V4.2 trên CSDL của worktree này (tên mô-đun riêng để START/STOP nhận đúng tiến trình)."""
import sys

from v42.worker import main
from . import db  # noqa: F401  (đăng ký các trường kế hoạch của V4.3)

if __name__ == "__main__":
    sys.exit(main())
