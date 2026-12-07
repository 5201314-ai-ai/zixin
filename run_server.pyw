"""Start the local review server without opening a console or browser."""

from __future__ import annotations

import os

from app import create_app


app = create_app()
port = int(os.environ.get("PORT", "5050"))
app.run(host="0.0.0.0", port=port, debug=False)
