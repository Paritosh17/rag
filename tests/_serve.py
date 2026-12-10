"""Start the app for the security checks, without the background Gemini model probe."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import uvicorn

from server.kb import KnowledgeBase

KnowledgeBase.check_models = lambda self, force=False: None  # the checks must not call Gemini

from server.app import app  # noqa: E402

if __name__ == "__main__":
    # Same proxy settings as the systemd unit: the local reverse proxy tells us who the real client is.
    uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]), log_level="warning",
                proxy_headers=True, forwarded_allow_ips="127.0.0.1")
