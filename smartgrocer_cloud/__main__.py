"""Run the cloud server: python -m smartgrocer_cloud  (Docker does this)."""
import os

import uvicorn

from .app import create_app

if __name__ == "__main__":
    uvicorn.run(create_app(), host="0.0.0.0", port=int(os.environ.get("PORT", "8800")), proxy_headers=True,
                forwarded_allow_ips="*")
