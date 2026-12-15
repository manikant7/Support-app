# supportapp

FastAPI backend and background worker, built as one image and run in two roles:

- `uvicorn supportapp.main:app`: HTTP API
- `python -m supportapp.worker`: background jobs

See the [root README](../../README.md) for how to run it.
