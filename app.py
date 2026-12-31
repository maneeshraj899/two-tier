import os
import re
import secrets
import socket
from datetime import datetime, timedelta, timezone
from functools import wraps

import click
import pymysql
from flask import (
    Flask, abort, flash, g, redirect, render_template, request, session, url_for,
)
from pymysql.cursors import DictCursor
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'dev-only-change-me')

# Users may delete their own feedback only within this window after posting.
# Admins can delete any feedback at any time.
FEEDBACK_DELETE_WINDOW = timedelta(minutes=5)

USERNAME_RE = re.compile(r'^[A-Za-z0-9_]{3,32}$')
EMAIL_RE = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')
MAX_NAME_LENGTH = 50
MAX_EMAIL_LENGTH = 254
MIN_PASSWORD_LENGTH = 8
MAX_FEEDBACK_LENGTH = 1000

DB_CONFIG = {
    'host': os.environ.get('MYSQL_HOST', 'localhost'),
    'port': int(os.environ.get('MYSQL_PORT', '3306')),
    'user': os.environ.get('MYSQL_USER', 'default_user'),
    'password': os.environ.get('MYSQL_PASSWORD', 'default_password'),
    'database': os.environ.get('MYSQL_DB', 'default_db'),
}

SCHEMA = [
    '''
    CREATE TABLE IF NOT EXISTS users (
        id INT AUTO_INCREMENT PRIMARY KEY,
        username VARCHAR(32) NOT NULL UNIQUE,
        first_name VARCHAR(50) NOT NULL DEFAULT '',
        last_name VARCHAR(50) NOT NULL DEFAULT '',
        email VARCHAR(254) NULL UNIQUE,
        password_hash VARCHAR(255) NOT NULL,
        is_admin TINYINT(1) NOT NULL DEFAULT 0,
        created_at DATETIME NOT NULL
    );
    ''',
    '''
    CREATE TABLE IF NOT EXISTS feedback (
        id INT AUTO_INCREMENT PRIMARY KEY,
        user_id INT NOT NULL,
        message TEXT NOT NULL,
        created_at DATETIME NOT NULL,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    );
    ''',
]

# Columns added after the first release; applied to pre-existing users tables.
USER_PROFILE_COLUMNS = {
    'first_name': "VARCHAR(50) NOT NULL DEFAULT ''",
    'last_name': "VARCHAR(50) NOT NULL DEFAULT ''",
    'email': 'VARCHAR(254) NULL UNIQUE',
}
MYSQL_DUPLICATE_COLUMN = 1060

_db_ready = False


def utcnow():
    # Naive UTC datetime, matching what is stored in DATETIME columns.
    return datetime.now(timezone.utc).replace(tzinfo=None)


def get_conn():
    return pymysql.connect(**DB_CONFIG, cursorclass=DictCursor, autocommit=True)


def fetch_one(sql, args=()):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, args)
            return cur.fetchone()
    finally:
        conn.close()


def fetch_all(sql, args=()):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, args)
            return cur.fetchall()
    finally:
        conn.close()


def execute(sql, args=()):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, args)
            return cur.lastrowid
    finally:
        conn.close()


def add_missing_user_columns(cur):
    cur.execute(
        'SELECT COLUMN_NAME AS name FROM information_schema.COLUMNS '
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'users'"
    )
    existing = {row['name'].lower() for row in cur.fetchall()}
    for name, definition in USER_PROFILE_COLUMNS.items():
        if name in existing:
            continue
        try:
            cur.execute(f'ALTER TABLE users ADD COLUMN {name} {definition}')
        except pymysql.MySQLError as exc:
            # Another app instance may have added it in the meantime.
            if exc.args[0] != MYSQL_DUPLICATE_COLUMN:
                raise


def init_db():
    global _db_ready
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            for statement in SCHEMA:
                cur.execute(statement)
            add_missing_user_columns(cur)
    finally:
        conn.close()
    _db_ready = True


def ensure_db():
    # Idempotent schema creation on first use, so the app also works under
    # gunicorn and when the database comes up after the app does.
    if not _db_ready:
        init_db()


@app.before_request
def prepare_request():
    if request.endpoint == 'health':
        return
    ensure_db()
    if request.method == 'POST':
        token = session.get('csrf_token')
        if not token or not secrets.compare_digest(request.form.get('csrf_token', ''), token):
            abort(400, description='Invalid or missing CSRF token.')


@app.context_processor
def inject_globals():
    if 'csrf_token' not in session:
        session['csrf_token'] = secrets.token_hex(16)
    return {'csrf_token': session['csrf_token'], 'current_user': current_user()}


def current_user():
    if 'user_id' not in session:
        return None
    if 'current_user_row' not in g:
        g.current_user_row = fetch_one(
            'SELECT id, username, first_name, last_name, is_admin FROM users WHERE id = %s',
            (session['user_id'],),
        )
    return g.current_user_row


@app.template_global()
def full_name(row):
    name = f"{row.get('first_name') or ''} {row.get('last_name') or ''}".strip()
    return name or row['username']


@app.template_global()
def initials(row):
    return ''.join(part[0] for part in full_name(row).split()[:2]).upper()


@app.template_global()
def avatar_hue(row):
    return sum(map(ord, row['username'])) * 37 % 360


def login_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if current_user() is None:
            return redirect(url_for('login'))
        return view(*args, **kwargs)
    return wrapper


def admin_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        user = current_user()
        if user is None:
            return redirect(url_for('login'))
        if not user['is_admin']:
            abort(403)
        return view(*args, **kwargs)
    return wrapper


def can_delete_feedback(user_id, is_admin, owner_id, created_at, now):
    """Admins may delete anything. Owners may delete within the 5-minute window."""
    if is_admin:
        return True
    return user_id == owner_id and now - created_at <= FEEDBACK_DELETE_WINDOW


def validate_credentials(username, password):
    if not USERNAME_RE.match(username or ''):
        return 'Username must be 3-32 characters: letters, digits or underscore.'
    if len(password or '') < MIN_PASSWORD_LENGTH:
        return f'Password must be at least {MIN_PASSWORD_LENGTH} characters.'
    return None


def validate_profile(first_name, last_name, email):
    for label, value in (('First name', first_name), ('Last name', last_name)):
        if not value:
            return f'{label} is required.'
        if len(value) > MAX_NAME_LENGTH:
            return f'{label} must be {MAX_NAME_LENGTH} characters or fewer.'
    if len(email) > MAX_EMAIL_LENGTH or not EMAIL_RE.match(email):
        return 'Enter a valid email address.'
    return None


@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
def error_page(error):
    return render_template('error.html', error=error), error.code


@app.route('/health')
def health():
    # Deliberately does not touch the database, so a DB blip does not mark every
    # web instance unhealthy at once.
    return {'status': 'ok'}


@app.route('/signup', methods=['GET', 'POST'])
def signup():
    if request.method == 'POST':
        form = {
            name: request.form.get(name, '').strip()
            for name in ('first_name', 'last_name', 'email', 'username')
        }
        form['email'] = form['email'].lower()
        password = request.form.get('password', '')
        error = (
            validate_profile(form['first_name'], form['last_name'], form['email'])
            or validate_credentials(form['username'], password)
        )
        if error is None and fetch_one('SELECT id FROM users WHERE username = %s', (form['username'],)):
            error = 'That username is already taken.'
        if error is None and fetch_one('SELECT id FROM users WHERE email = %s', (form['email'],)):
            error = 'An account with that email already exists.'
        if error is None:
            try:
                execute(
                    'INSERT INTO users (username, first_name, last_name, email, password_hash, '
                    'is_admin, created_at) VALUES (%s, %s, %s, %s, %s, 0, %s)',
                    (form['username'], form['first_name'], form['last_name'], form['email'],
                     generate_password_hash(password), utcnow()),
                )
            except pymysql.IntegrityError:
                error = 'That username or email is already registered.'
        if error:
            flash(error, 'error')
            return render_template('signup.html', form=form), 400
        flash('Account created. Please log in.', 'success')
        return redirect(url_for('login'))
    return render_template('signup.html', form={})


@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        user = fetch_one(
            'SELECT id, password_hash FROM users WHERE username = %s', (username,)
        )
        if user is None or not check_password_hash(user['password_hash'], password):
            flash('Invalid username or password.', 'error')
            return render_template('login.html', username=username), 401
        session.clear()
        session['user_id'] = user['id']
        session['csrf_token'] = secrets.token_hex(16)
        return redirect(url_for('index'))
    return render_template('login.html', username='')


@app.route('/logout', methods=['POST'])
def logout():
    session.clear()
    return redirect(url_for('login'))


@app.route('/')
@login_required
def index():
    feedback_rows = fetch_all(
        '''
        SELECT f.id, f.message, f.created_at, f.user_id, u.username, u.first_name, u.last_name
        FROM feedback f JOIN users u ON u.id = f.user_id
        ORDER BY f.created_at DESC, f.id DESC
        '''
    )
    user = current_user()
    now = utcnow()
    feedback = []
    for row in feedback_rows:
        can_delete = can_delete_feedback(
            user['id'], user['is_admin'], row['user_id'], row['created_at'], now
        )
        seconds_left = None
        if can_delete and not user['is_admin']:
            seconds_left = int((FEEDBACK_DELETE_WINDOW - (now - row['created_at'])).total_seconds())
        feedback.append({**row, 'can_delete': can_delete, 'seconds_left': seconds_left})
    return render_template('index.html', feedback=feedback, hostname=socket.gethostname(),
                           max_length=MAX_FEEDBACK_LENGTH)


@app.route('/feedback', methods=['POST'])
@login_required
def create_feedback():
    message = request.form.get('message', '').strip()
    if not message:
        flash('Feedback cannot be empty.', 'error')
    elif len(message) > MAX_FEEDBACK_LENGTH:
        flash(f'Feedback must be {MAX_FEEDBACK_LENGTH} characters or fewer.', 'error')
    else:
        execute(
            'INSERT INTO feedback (user_id, message, created_at) VALUES (%s, %s, %s)',
            (current_user()['id'], message, utcnow()),
        )
        flash('Feedback posted. You can delete it within 5 minutes.', 'success')
    return redirect(url_for('index'))


@app.route('/feedback/<int:feedback_id>/delete', methods=['POST'])
@login_required
def delete_feedback(feedback_id):
    row = fetch_one('SELECT user_id, created_at FROM feedback WHERE id = %s', (feedback_id,))
    if row is None:
        abort(404)
    user = current_user()
    if not can_delete_feedback(user['id'], user['is_admin'], row['user_id'], row['created_at'], utcnow()):
        flash('You can only delete your own feedback within 5 minutes of posting it.', 'error')
    else:
        execute('DELETE FROM feedback WHERE id = %s', (feedback_id,))
        flash('Feedback deleted.', 'success')
    return redirect(url_for('index'))


@app.route('/admin')
@admin_required
def admin_panel():
    users = fetch_all(
        'SELECT id, username, first_name, last_name, email, is_admin, created_at '
        'FROM users ORDER BY created_at DESC'
    )
    feedback = fetch_all(
        '''
        SELECT f.id, f.message, f.created_at, u.username, u.first_name, u.last_name
        FROM feedback f JOIN users u ON u.id = f.user_id
        ORDER BY f.created_at DESC, f.id DESC
        '''
    )
    return render_template('admin.html', users=users, feedback=feedback)


@app.route('/admin/users/<int:user_id>/delete', methods=['POST'])
@admin_required
def admin_delete_user(user_id):
    if user_id == current_user()['id']:
        flash('You cannot delete your own admin account.', 'error')
    elif fetch_one('SELECT id FROM users WHERE id = %s', (user_id,)) is None:
        abort(404)
    else:
        # feedback rows are removed by ON DELETE CASCADE
        execute('DELETE FROM users WHERE id = %s', (user_id,))
        flash('User and their feedback deleted.', 'success')
    return redirect(url_for('admin_panel'))


@app.route('/admin/feedback/<int:feedback_id>/delete', methods=['POST'])
@admin_required
def admin_delete_feedback(feedback_id):
    execute('DELETE FROM feedback WHERE id = %s', (feedback_id,))
    flash('Feedback deleted.', 'success')
    return redirect(url_for('admin_panel'))


@app.cli.command('create-admin')
@click.argument('username')
@click.password_option()
def create_admin(username, password):
    """Create an admin account (or promote an existing user to admin)."""
    ensure_db()
    error = validate_credentials(username, password)
    if error:
        raise click.ClickException(error)
    existing = fetch_one('SELECT id FROM users WHERE username = %s', (username,))
    if existing:
        execute('UPDATE users SET is_admin = 1 WHERE id = %s', (existing['id'],))
        click.echo(f'Promoted existing user "{username}" to admin.')
    else:
        execute(
            'INSERT INTO users (username, password_hash, is_admin, created_at) VALUES (%s, %s, 1, %s)',
            (username, generate_password_hash(password), utcnow()),
        )
        click.echo(f'Created admin "{username}".')


if __name__ == '__main__':
    init_db()
    app.run(host='0.0.0.0', port=5000, debug=os.environ.get('FLASK_DEBUG') == '1')
