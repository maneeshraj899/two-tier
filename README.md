# two-tier

A two-tier Flask + MySQL feedback app, modeled on
[LondheShubham153/two-tier-flask-app](https://github.com/LondheShubham153/two-tier-flask-app).

## Features

- Sign up with first name, last name, email, a unique username and a password; then log in.
- Logged-in users submit feedback and can delete their own feedback within 5 minutes of posting (a countdown shows the time left).
- Admin accounts can delete any user account and any feedback, via `/admin`.
- Responsive UI with no external CDN dependencies (`templates/` and `static/`).

Email addresses are shown only on the admin page. Databases created by an earlier version gain the profile columns automatically; existing accounts are kept.

## Run with Docker

```bash
docker compose up -d --build
```

The app runs at http://localhost:5000. MySQL credentials and `SECRET_KEY` are set in `docker-compose.yml`; change them for anything beyond a demo.

## Create an admin account

Admins are not created from the signup page. Use the CLI inside the container:

```bash
docker compose exec flask-app flask --app app create-admin <username>
```

It prompts for the password. For non-interactive use, pipe it through stdin:

```bash
printf 'yourpassword\nyourpassword\n' | docker compose exec -T flask-app flask --app app create-admin <username>
```

## Run tests

```bash
pip install -r requirements.txt
pytest -q tests
```

## Configuration

Environment variables: `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_USER`, `MYSQL_PASSWORD`, `MYSQL_DB`, `SECRET_KEY`.
