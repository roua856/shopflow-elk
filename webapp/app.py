"""Entry point: gunicorn starts the application with `app:app`."""
from factory import create_app

app = create_app()
