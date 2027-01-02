# doclens-api

The API for **DocLens**, a small platform that extracts chosen fields from documents.
A user defines up to 8 fields, uploads an invoice or receipt, and gets the fields back as data.

```
Browser ──> API ──> RabbitMQ ──> Worker ──> vision model
             │                     │
             └──── Postgres, file storage ────┘
```

The API handles login, models, uploads and job status. It never calls the vision model. That is the
job of [doclens-worker](https://github.com/LouisAnhTran/doclens-worker).

**Built with:** FastAPI, SQLAlchemy, Alembic, aio-pika, OpenTelemetry.

## Design notes

- **Login:** Google sign-in with PKCE, `state` and `nonce`. Google's tokens are not stored. Session
  cookies are HttpOnly, and only their hash is saved.
- **Privacy:** every query is limited to the signed-in user. Other people's data returns 404.
- **Uploads:** file type is decided by content, not name. Size, page count and damage are checked
  before a job is created.
- **Queue:** RabbitMQ must confirm each message. If it cannot, the job is marked failed and the user
  can retry it.
- **Daily limit:** counted in one database statement, so parallel uploads cannot pass it.
- **Worker access:** the worker's database user can read documents, fields and jobs, and update only a
  job's progress.

Known limit: if the API stops between saving a job and publishing it, that job stays `queued`.

## Run it

Needs Python 3.13, and Postgres, RabbitMQ and S3-compatible storage.

```sh
python3.13 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
cp .env.example .env          # then fill it in
.venv/bin/alembic upgrade head
.venv/bin/uvicorn app.main:app --port 8200 --reload
```

For Google login, create an OAuth client of type "Web application" with the redirect address
`http://localhost:5190/api/auth/google/callback`.

## Test it

```sh
.venv/bin/ruff check . && .venv/bin/python -m pytest
```

The tests use real Postgres, RabbitMQ and storage, in separate test areas (`doclens_test` and
`doclens-test`). Only Google is faked.
