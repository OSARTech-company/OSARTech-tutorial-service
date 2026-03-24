from flask import Flask, jsonify, render_template, redirect, url_for, request, flash, session, abort, send_file
from flask_login import LoginManager, login_user, logout_user, login_required, current_user
from flask_wtf.csrf import CSRFProtect
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_migrate import Migrate
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from werkzeug.utils import secure_filename
from datetime import datetime, timedelta
import time
from functools import wraps
from sqlalchemy import or_, func
import markdown
import io
import zipfile
import json
import random
import math
import os
import re
import uuid
import shutil
import subprocess
import logging
from dotenv import load_dotenv

# Load environment variables from .env if present
load_dotenv()

from lesson_content import (
    PRACTICE_TASKS,
    LESSON_TASK_SETS,
    LESSON_FLOWS,
    PYTHON_LESSONS,
    HTML_LESSONS,
)

# Environment
app_env = os.environ.get('APP_ENV', 'development').lower()
is_production = app_env == 'production'

# Super admin identity (only this account has admin access)
SUPER_ADMIN_USERNAME = os.environ.get('SUPER_ADMIN_USERNAME')
SUPER_ADMIN_EMAIL = os.environ.get('SUPER_ADMIN_EMAIL') or SUPER_ADMIN_USERNAME
SUPER_ADMIN_PASSWORD = os.environ.get('SUPER_ADMIN_PASSWORD')
if not is_production:
    SUPER_ADMIN_USERNAME = SUPER_ADMIN_USERNAME or 'osartech3@gmail.com'
    SUPER_ADMIN_PASSWORD = SUPER_ADMIN_PASSWORD or 'osartech2026'
    SUPER_ADMIN_EMAIL = SUPER_ADMIN_EMAIL or SUPER_ADMIN_USERNAME

# Initialize Flask app
app = Flask(__name__)

# Database configuration
basedir = os.path.abspath(os.path.dirname(__file__))
default_sqlite = 'sqlite:///' + os.path.join(basedir, 'tutorial_service.db')
app.config['SQLALCHEMY_DATABASE_URI'] = os.environ.get('DATABASE_URL', default_sqlite)
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'dev-secret-key-change-me')
app.config['DEBUG'] = False if is_production else os.environ.get('FLASK_DEBUG', '0') == '1'
app.config['TEMPLATES_AUTO_RELOAD'] = not is_production
app.config['SESSION_COOKIE_SECURE'] = is_production
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['WTF_CSRF_TIME_LIMIT'] = 3600
app.config['SEND_FILE_MAX_AGE_DEFAULT'] = 0 if not is_production else 31536000
app.config['STATIC_VERSION'] = os.environ.get('STATIC_VERSION') or (str(int(time.time())) if not is_production else '1')
app.config['APP_LOGO'] = os.environ.get('APP_LOGO', 'img/osartech-logo.png')
app.config['PASSWORD_RESET_MAX_AGE_SECONDS'] = int(os.environ.get('PASSWORD_RESET_MAX_AGE_SECONDS', '3600'))
app.config['VIDEO_UPLOAD_FOLDER'] = os.path.join(app.static_folder, 'uploads', 'videos')
app.config['MAX_CONTENT_LENGTH'] = int(os.environ.get('MAX_UPLOAD_MB', '500')) * 1024 * 1024
app.config['VIDEO_CHUNK_FOLDER'] = os.path.join(basedir, 'tmp', 'video_chunks')
app.config['VIDEO_CHUNK_SIZE_BYTES'] = int(os.environ.get('VIDEO_CHUNK_SIZE_MB', '8')) * 1024 * 1024
app.config['FFPROBE_PATH'] = os.environ.get('FFPROBE_PATH', 'ffprobe')
app.config['FFPROBE_TIMEOUT_SECONDS'] = int(os.environ.get('FFPROBE_TIMEOUT_SECONDS', '8'))
app.config['APP_NAME'] = os.environ.get('APP_NAME', 'OSAR Tech')
ALLOWED_VIDEO_EXTENSIONS = {'mp4', 'webm', 'ogg', 'mov', 'm4v'}

logging.basicConfig(
    level=logging.INFO if is_production else logging.DEBUG,
    format='[%(asctime)s] %(levelname)s in %(module)s: %(message)s'
)

# Jinja filter to load quiz options JSON
@app.template_filter('loads')
def json_loads_filter(value):
    try:
        return json.loads(value) if value else []
    except json.JSONDecodeError:
        return []

# Import db from models and initialize with app
from models import db
db.init_app(app)
# Import models
from models import Category, Tutorial, Tag, User, StudentProfile, StudyPlan, Enrollment, Comment, QuizQuestion, QuizAttempt, QuizAnswer, Favorite, LessonNote, TutorialVideo

# Security and rate limiting
csrf = CSRFProtect(app)
rate_storage = os.environ.get('RATE_LIMIT_STORAGE_URI') or 'memory://'
limiter = Limiter(get_remote_address, app=app, storage_uri=rate_storage, default_limits=["200 per day", "50 per hour"])
migrate = Migrate(app, db)

@app.after_request
def add_cache_headers(response):
    if not is_production:
        response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
        response.headers['Pragma'] = 'no-cache'
        response.headers['Expires'] = '0'
    return response

@app.route('/favicon.ico')
def favicon():
    favicon_path = os.path.join(app.static_folder, 'favicon.ico')
    if os.path.exists(favicon_path):
        return send_file(favicon_path, mimetype='image/x-icon')
    return ('', 204)

@app.route('/sw.js')
def service_worker_stub():
    return ('', 204)

@app.errorhandler(400)
def handle_bad_request(error):
    return error_response(400, 'Bad request.')

@app.errorhandler(403)
def handle_forbidden(error):
    return error_response(403, 'You are not allowed to access this resource.')

@app.errorhandler(404)
def handle_not_found(error):
    return error_response(404, 'The page you are looking for was not found.')

@app.errorhandler(413)
def handle_payload_too_large(error):
    mb_limit = int(app.config['MAX_CONTENT_LENGTH'] / (1024 * 1024))
    return error_response(413, f'Upload is too large. Maximum allowed size is {mb_limit}MB.')

@app.errorhandler(500)
def handle_internal_error(error):
    app.logger.exception('Unhandled server error: %s', error)
    return error_response(500, 'An unexpected error occurred. Please try again.')

def slugify(value):
    """Basic slugify for names and titles."""
    value = re.sub(r'[^a-zA-Z0-9\\s-]', '', str(value))
    value = value.strip().lower()
    value = re.sub(r'[\\s-]+', '-', value)
    return value

def parse_bool(value, default=False):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ('1', 'true', 'yes', 'y', 'on')

def parse_int(value, field_name='value', minimum=None, maximum=None):
    if value is None or str(value).strip() == '':
        raise ValueError(f'{field_name} is required')
    if not str(value).strip().isdigit():
        raise ValueError(f'{field_name} must be a number')
    parsed = int(value)
    if minimum is not None and parsed < minimum:
        raise ValueError(f'{field_name} must be >= {minimum}')
    if maximum is not None and parsed > maximum:
        raise ValueError(f'{field_name} must be <= {maximum}')
    return parsed

def parse_optional_int(value, field_name='value', minimum=None, maximum=None, default=None):
    if value is None or str(value).strip() == '':
        return default
    return parse_int(value, field_name=field_name, minimum=minimum, maximum=maximum)

def wants_json_response():
    if request.path.startswith('/api/'):
        return True
    if request.is_json:
        return True
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return True
    return request.accept_mimetypes['application/json'] > request.accept_mimetypes['text/html']

def error_response(status_code, message):
    if wants_json_response():
        return jsonify({'error': message}), status_code
    return render_template('error.html', status_code=status_code, message=message), status_code

def get_payload():
    data = request.get_json(silent=True)
    if data is None:
        data = request.form.to_dict() if request.form else {}
    return data or {}

def allowed_video_file(filename):
    if not filename or '.' not in filename:
        return False
    extension = filename.rsplit('.', 1)[1].lower()
    return extension in ALLOWED_VIDEO_EXTENSIONS

def is_video_signature(header_bytes):
    if not header_bytes:
        return False
    if header_bytes.startswith(b'OggS'):
        return True
    if header_bytes.startswith(b'\x1A\x45\xDF\xA3'):
        return True
    # MP4/MOV/M4V family generally contains "ftyp" at offset 4.
    if len(header_bytes) >= 12 and header_bytes[4:8] == b'ftyp':
        return True
    return False

def ffprobe_has_video_stream(path):
    ffprobe_bin = app.config.get('FFPROBE_PATH') or 'ffprobe'
    timeout_seconds = app.config.get('FFPROBE_TIMEOUT_SECONDS', 8)
    cmd = [
        ffprobe_bin,
        '-v', 'error',
        '-select_streams', 'v:0',
        '-show_entries', 'stream=codec_type',
        '-of', 'csv=p=0',
        path
    ]
    try:
        result = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout_seconds
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return None
    if result.returncode != 0:
        return False
    output = (result.stdout or '').strip().lower()
    return output == 'video'

def get_ffprobe_health():
    ffprobe_bin = app.config.get('FFPROBE_PATH') or 'ffprobe'
    timeout_seconds = app.config.get('FFPROBE_TIMEOUT_SECONDS', 8)
    health = {
        'ffprobe_path': ffprobe_bin,
        'timeout_seconds': timeout_seconds,
        'available': False,
        'version': None,
        'error': None
    }
    try:
        result = subprocess.run(
            [ffprobe_bin, '-version'],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout_seconds
        )
        if result.returncode != 0:
            health['error'] = (result.stderr or 'ffprobe returned non-zero exit code').strip()
            return health
        first_line = (result.stdout or '').splitlines()
        health['version'] = first_line[0] if first_line else 'unknown'
        health['available'] = True
        return health
    except FileNotFoundError:
        health['error'] = 'ffprobe executable not found'
    except subprocess.TimeoutExpired:
        health['error'] = f'ffprobe timed out after {timeout_seconds}s'
    except OSError as exc:
        health['error'] = str(exc)
    return health

def is_valid_video_upload(file_storage):
    if not file_storage:
        return False
    stream = file_storage.stream
    if not stream:
        return False
    current_pos = stream.tell()
    header = stream.read(16)
    stream.seek(current_pos)
    return is_video_signature(header)

def is_valid_video_file_path(path):
    if not os.path.exists(path):
        return False
    try:
        with open(path, 'rb') as video_file:
            header = video_file.read(16)
    except OSError:
        return False
    if not is_video_signature(header):
        return False
    # Strict validation when ffprobe is available, graceful fallback when not.
    ffprobe_result = ffprobe_has_video_stream(path)
    if ffprobe_result is None:
        return True
    return ffprobe_result

def create_tutorial_video_record(tutorial, relative_path, title, language, sort_order):
    safe_sort_order = parse_optional_int(sort_order, field_name='sort_order', minimum=0, default=0)
    video = TutorialVideo(
        tutorial_id=tutorial.id,
        language=language or (tutorial.study_plan.language if tutorial.study_plan else 'General'),
        title=title or tutorial.title,
        file_path=relative_path,
        sort_order=safe_sort_order,
        uploaded_by=current_user.id
    )
    db.session.add(video)
    db.session.commit()
    return video

def get_token_serializer():
    return URLSafeTimedSerializer(app.config['SECRET_KEY'], salt='osar-tech-auth')

def generate_password_reset_token(user):
    payload = {'uid': user.id, 'email': user.email}
    return get_token_serializer().dumps(payload)

def verify_password_reset_token(token):
    try:
        payload = get_token_serializer().loads(
            token,
            max_age=app.config['PASSWORD_RESET_MAX_AGE_SECONDS']
        )
    except (BadSignature, SignatureExpired):
        return None
    user_id = payload.get('uid')
    email = payload.get('email')
    if not user_id or not email:
        return None
    user = db.session.get(User, int(user_id))
    if not user or user.email != email:
        return None
    return user

def compute_streak(user_id):
    dates = [
        prog.completed_at.date()
        for prog in TutorialProgress.query.filter_by(user_id=user_id, status='completed').all()
        if prog.completed_at
    ]
    if not dates:
        return 0
    unique_dates = set(dates)
    streak = 0
    current = datetime.utcnow().date()
    while current in unique_dates:
        streak += 1
        current = current - timedelta(days=1)
    return streak








def get_lesson_flow(slug):
    flow = LESSON_FLOWS.get(slug)
    if not flow:
        set_flow = LESSON_TASK_SETS.get(slug)
        if not set_flow:
            return None
        steps = [
            {
                'title': 'Lesson overview',
                'body': f"### {set_flow.get('title')}\n{set_flow.get('intro', '')}"
            },
            {
                'title': 'Key ideas',
                'body': f"### Key ideas\n{set_flow.get('concepts', '')}"
            }
        ]
        for idx, task in enumerate(set_flow.get('tasks', []), start=1):
            steps.append({
                'title': f'Practice task {idx}',
                'body': "### Try it yourself\nFollow the instruction and run your code.",
                'task': task
            })
        flow = {
            'title': set_flow.get('title'),
            'steps': steps
        }
    rendered_steps = []
    for step in flow.get('steps', []):
        rendered = dict(step)
        body = step.get('body', '')
        rendered['body_html'] = markdown.markdown(
            body,
            extensions=['fenced_code', 'tables']
        )
        rendered_steps.append(rendered)
    video_paths = flow.get('video_paths')
    if not video_paths and flow.get('video_path'):
        video_paths = [flow.get('video_path')]
    return {
        'title': flow.get('title'),
        'video_url': flow.get('video_url'),
        'video_path': flow.get('video_path'),
        'video_paths': video_paths,
        'steps': rendered_steps
    }

def is_super_admin(user):
    if not SUPER_ADMIN_USERNAME:
        return False
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    return user.username == SUPER_ADMIN_USERNAME or user.email == SUPER_ADMIN_EMAIL

def admin_required(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated:
            return login_manager.unauthorized()
        if not is_super_admin(current_user):
            abort(403)
        return func(*args, **kwargs)
    return wrapper

@app.context_processor
def inject_super_admin_flag():
    return {
        'is_super_admin_user': is_super_admin(current_user),
        'static_version': app.config.get('STATIC_VERSION', '1'),
        'app_logo': app.config.get('APP_LOGO', 'img/osartech-logo.png'),
        'app_name': app.config.get('APP_NAME', 'OSAR Tech')
    }

class TutorialProgress(db.Model):
    """Track tutorial progress per user/enrollment."""
    __tablename__ = 'tutorial_progress'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    enrollment_id = db.Column(db.Integer, db.ForeignKey('enrollments.id'))
    tutorial_id = db.Column(db.Integer, db.ForeignKey('tutorials.id'), nullable=False)
    status = db.Column(db.String(20), default='in_progress')  # in_progress, completed
    started_at = db.Column(db.DateTime, default=datetime.utcnow)
    completed_at = db.Column(db.DateTime)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    user = db.relationship('User', backref=db.backref('tutorial_progress', lazy=True, cascade='all, delete-orphan'))
    enrollment = db.relationship('Enrollment', backref=db.backref('progress_entries', lazy=True, cascade='all, delete-orphan'))
    tutorial = db.relationship('Tutorial', backref=db.backref('progress_entries', lazy=True, cascade='all, delete-orphan'))

    __table_args__ = (
        db.UniqueConstraint('user_id', 'tutorial_id', name='uq_user_tutorial_progress'),
    )

    def to_dict(self):
        return {
            'id': self.id,
            'user_id': self.user_id,
            'enrollment_id': self.enrollment_id,
            'tutorial_id': self.tutorial_id,
            'status': self.status,
            'started_at': self.started_at.strftime('%Y-%m-%d') if self.started_at else None,
            'completed_at': self.completed_at.strftime('%Y-%m-%d') if self.completed_at else None
        }

class Notification(db.Model):
    """In-app notifications."""
    __tablename__ = 'notifications'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    message = db.Column(db.String(300), nullable=False)
    link = db.Column(db.String(200))
    is_read = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    user = db.relationship('User', backref=db.backref('notifications', lazy=True, cascade='all, delete-orphan'))

    def to_dict(self):
        return {
            'id': self.id,
            'message': self.message,
            'link': self.link,
            'is_read': self.is_read,
            'created_at': self.created_at.strftime('%Y-%m-%d %H:%M:%S') if self.created_at else None
        }

def create_notification(user_id, message, link=None):
    notification = Notification(user_id=user_id, message=message, link=link)
    db.session.add(notification)
    return notification

def notify_users_for_tutorial(tutorial):
    if not tutorial or not tutorial.is_published:
        return
    user_ids = set()
    if tutorial.study_plan_id:
        enrollments = Enrollment.query.filter_by(study_plan_id=tutorial.study_plan_id).all()
        user_ids.update([enroll.user_id for enroll in enrollments])
    if not user_ids:
        user_ids.update([user.id for user in User.query.all()])
    for user_id in user_ids:
        create_notification(
            user_id=user_id,
            message=f'New tutorial published: {tutorial.title}',
            link=f'/tutorials#{tutorial.id}'
        )

# Initialize Flask-Login
login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'login'

@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))

@app.route('/health/db')
@admin_required
def db_health():
    try:
        with db.engine.connect() as conn:
            result = conn.execute(db.text('SELECT current_database()'))
            db_name = result.scalar()
        return jsonify({'status': 'ok', 'database': db_name})
    except Exception as exc:
        return jsonify({'status': 'error', 'message': str(exc)}), 500

@app.route('/admin/health/media')
@admin_required
def media_health():
    ffprobe_health = get_ffprobe_health()
    upload_folder = app.config.get('VIDEO_UPLOAD_FOLDER')
    chunk_folder = app.config.get('VIDEO_CHUNK_FOLDER')
    upload_ok = False
    chunk_ok = False
    upload_error = None
    chunk_error = None

    try:
        os.makedirs(upload_folder, exist_ok=True)
        upload_ok = os.access(upload_folder, os.W_OK)
        if not upload_ok:
            upload_error = 'upload folder is not writable'
    except OSError as exc:
        upload_error = str(exc)

    try:
        os.makedirs(chunk_folder, exist_ok=True)
        chunk_ok = os.access(chunk_folder, os.W_OK)
        if not chunk_ok:
            chunk_error = 'chunk folder is not writable'
    except OSError as exc:
        chunk_error = str(exc)

    status_ok = ffprobe_health.get('available') and upload_ok and chunk_ok
    payload = {
        'status': 'ok' if status_ok else 'degraded',
        'ffprobe': ffprobe_health,
        'paths': {
            'video_upload_folder': upload_folder,
            'video_upload_folder_writable': upload_ok,
            'video_upload_folder_error': upload_error,
            'video_chunk_folder': chunk_folder,
            'video_chunk_folder_writable': chunk_ok,
            'video_chunk_folder_error': chunk_error
        }
    }
    return jsonify(payload), (200 if status_ok else 503)

def ensure_admin_user():
    """Ensure only the super admin exists as admin."""
    super_admin_username = SUPER_ADMIN_USERNAME
    super_admin_password = SUPER_ADMIN_PASSWORD
    super_admin_email = SUPER_ADMIN_EMAIL or SUPER_ADMIN_USERNAME
    if not super_admin_username or not super_admin_password:
        if is_production:
            raise RuntimeError('SUPER_ADMIN_USERNAME and SUPER_ADMIN_PASSWORD must be set in production.')
        print('Super admin credentials not set. Skipping auto-creation.')
        return

    super_admin = User.query.filter(
        (User.username == super_admin_username) | (User.email == super_admin_email)
    ).first()

    if not super_admin:
        super_admin = User(
            username=super_admin_username,
            email=super_admin_email
        )
        super_admin.set_password(super_admin_password)
        db.session.add(super_admin)
        db.session.commit()
        print(f'Created super admin user: {super_admin_username}')
    else:
        if super_admin.username != super_admin_username:
            if not User.query.filter_by(username=super_admin_username).first():
                super_admin.username = super_admin_username
        if super_admin.email != super_admin_email:
            if not User.query.filter_by(email=super_admin_email).first():
                super_admin.email = super_admin_email
        super_admin.set_password(super_admin_password)
        db.session.commit()

@app.cli.command('reset-db')
def reset_db():
    """Drop and recreate all tables (requires ALLOW_DB_RESET=1)."""
    if os.environ.get('ALLOW_DB_RESET') != '1':
        print('Skipping reset. Set ALLOW_DB_RESET=1 to allow database reset.')
        return
    with app.app_context():
        db.drop_all()
        db.create_all()
        print('Database reset completed.')

@app.cli.command('seed')
def seed_db():
    """Seed the database with the Python beginner curriculum."""
    with app.app_context():
        created = create_python_beginner_curriculum()
        if created:
            print(f'Python curriculum created: {created} lessons.')
        else:
            print('Python curriculum already initialized.')

# Create database tables (skip auto-create in production; use migrations instead)
with app.app_context():
    if not is_production:
        db.create_all()
    ensure_admin_user()
    if os.environ.get('SECRET_KEY') in (None, '', 'dev-secret-key-change-me'):
        print('Warning: SECRET_KEY is not set. Use an environment variable for production.')

# Landing page (pre-login) - About programming, Python, etc.
@app.route('/')
def landing():
    """Pre-login landing page with programming info"""
    if current_user.is_authenticated:
        return redirect(url_for('index'))
    return render_template('landing.html')

@app.route('/home')
@login_required
def index():
    """Home page for logged-in users"""
    categories_count = Category.query.count()
    tutorials_count = Tutorial.query.count()
    recent_tutorials = Tutorial.query.filter_by(is_published=True).order_by(Tutorial.created_at.desc()).limit(6).all()
    
    # Check if user has student profile
    has_profile = hasattr(current_user, 'student_profile') and current_user.student_profile is not None
    
    active_enrollment = Enrollment.query.filter_by(user_id=current_user.id, status='active').first()
    progress_overview = None
    if active_enrollment:
        plan_tutorials = Tutorial.query.filter_by(
            study_plan_id=active_enrollment.study_plan_id,
            is_published=True
        ).order_by(Tutorial.created_at.asc()).all()
        plan_ids = [tut.id for tut in plan_tutorials]
        completed_ids = set(
            prog.tutorial_id for prog in TutorialProgress.query.filter(
                TutorialProgress.user_id == current_user.id,
                TutorialProgress.status == 'completed',
                TutorialProgress.tutorial_id.in_(plan_ids)
            ).all()
        ) if plan_ids else set()
        total = len(plan_ids)
        completed = len(completed_ids)
        percent = int((completed / total) * 100) if total else 0
        next_up = None
        for item in plan_tutorials:
            if item.id not in completed_ids:
                next_up = item
                break
        progress_overview = {
            'plan': active_enrollment.study_plan.name if active_enrollment.study_plan else active_enrollment.language,
            'total': total,
            'completed': completed,
            'percent': percent,
            'next_up': next_up
        }

    streak_days = compute_streak(current_user.id)
    top_learners = db.session.query(
        User.username,
        func.count(TutorialProgress.id).label('completed_count')
    ).join(TutorialProgress, TutorialProgress.user_id == User.id).filter(
        TutorialProgress.status == 'completed'
    ).group_by(User.id).order_by(func.count(TutorialProgress.id).desc()).limit(5).all()

    return render_template(
        'index.html',
        categories_count=categories_count,
        tutorials_count=tutorials_count,
        recent_tutorials=recent_tutorials,
        has_profile=has_profile,
        progress_overview=progress_overview,
        streak_days=streak_days,
        top_learners=top_learners
    )

@app.route('/categories')
@login_required
def get_categories():
    page = max(int(request.args.get('page', 1)), 1)
    per_page = min(int(request.args.get('per_page', 9)), 50)
    base_query = Category.query.order_by(Category.name.asc())
    total = base_query.count()
    categories = base_query.offset((page - 1) * per_page).limit(per_page).all()
    total_pages = max(1, math.ceil(total / per_page)) if per_page else 1
    pagination = {
        'page': page,
        'per_page': per_page,
        'total': total,
        'total_pages': total_pages,
        'has_prev': page > 1,
        'has_next': page < total_pages
    }
    return render_template('categories.html', categories=categories, pagination=pagination)

@app.route('/tutorials')
@login_required
def get_tutorials():
    page = max(int(request.args.get('page', 1)), 1)
    per_page = min(int(request.args.get('per_page', 9)), 50)
    q = request.args.get('q', '').strip()
    tag = request.args.get('tag')
    difficulty = request.args.get('difficulty')
    category = request.args.get('category')
    language = request.args.get('language')

    base_query = Tutorial.query.filter_by(is_published=True)
    if q:
        like = f'%{q}%'
        base_query = base_query.filter(
            or_(
                Tutorial.title.ilike(like),
                Tutorial.description.ilike(like),
                Tutorial.content.ilike(like)
            )
        )
    if difficulty:
        base_query = base_query.filter(Tutorial.difficulty.ilike(difficulty))
    if category:
        if str(category).isdigit():
            base_query = base_query.filter_by(category_id=int(category))
        else:
            base_query = base_query.join(Category).filter(
                or_(
                    Category.slug == category,
                    Category.name.ilike(category)
                )
            )
    if language:
        base_query = base_query.join(StudyPlan, isouter=True).filter(StudyPlan.language.ilike(language))
    if tag:
        base_query = base_query.join(Tutorial.tags).filter(
            or_(
                Tag.slug == tag,
                Tag.name.ilike(tag)
            )
        )

    base_query = base_query.distinct()
    base_query = base_query.order_by(Tutorial.created_at.asc())
    total = base_query.count()
    tutorials = base_query.offset((page - 1) * per_page).limit(per_page).all()
    total_pages = max(1, math.ceil(total / per_page)) if per_page else 1
    pagination = {
        'page': page,
        'per_page': per_page,
        'total': total,
        'total_pages': total_pages,
        'has_prev': page > 1,
        'has_next': page < total_pages
    }
    categories = Category.query.order_by(Category.name.asc()).all()
    filters = {
        'q': q,
        'tag': tag,
        'difficulty': difficulty,
        'category': category,
        'language': language
    }
    return render_template('tutorials.html', tutorials=tutorials, pagination=pagination, categories=categories, filters=filters)

def build_tutorial_context(slug, increment_views=False):
    tutorial = Tutorial.query.filter_by(slug=slug, is_published=True).first_or_404()
    if increment_views:
        tutorial.views = (tutorial.views or 0) + 1
        db.session.commit()

    tags = tutorial.tags.all() if hasattr(tutorial, 'tags') else []
    comments = Comment.query.filter_by(tutorial_id=tutorial.id).order_by(Comment.created_at.desc()).all()
    progress = TutorialProgress.query.filter_by(
        user_id=current_user.id,
        tutorial_id=tutorial.id
    ).first()

    rendered_content = markdown.markdown(
        tutorial.content or "",
        extensions=['fenced_code', 'tables']
    )

    plan_tutorials = []
    completed_ids = set()
    progress_summary = None
    if tutorial.study_plan_id:
        plan_tutorials = Tutorial.query.filter_by(
            study_plan_id=tutorial.study_plan_id,
            is_published=True
        ).order_by(Tutorial.created_at.asc()).all()
        plan_ids = [tut.id for tut in plan_tutorials]
        if plan_ids:
            completed_ids = set(
                prog.tutorial_id for prog in TutorialProgress.query.filter(
                    TutorialProgress.user_id == current_user.id,
                    TutorialProgress.status == 'completed',
                    TutorialProgress.tutorial_id.in_(plan_ids)
                ).all()
            )
        total = len(plan_ids)
        completed = len(completed_ids)
        percent = int((completed / total) * 100) if total else 0
        next_incomplete = None
        for item in plan_tutorials:
            if item.id not in completed_ids:
                next_incomplete = item
                break
        progress_summary = {
            'total': total,
            'completed': completed,
            'percent': percent,
            'next_incomplete': next_incomplete
        }

    prev_tutorial = None
    next_tutorial = None
    if plan_tutorials:
        idx = next((i for i, tut in enumerate(plan_tutorials) if tut.id == tutorial.id), None)
        if idx is not None:
            if idx > 0:
                prev_tutorial = plan_tutorials[idx - 1]
            if idx < len(plan_tutorials) - 1:
                next_tutorial = plan_tutorials[idx + 1]

    is_favorite = Favorite.query.filter_by(
        user_id=current_user.id,
        tutorial_id=tutorial.id
    ).first() is not None

    quiz_questions = QuizQuestion.query.filter_by(tutorial_id=tutorial.id).all()
    randomized_questions = quiz_questions[:]
    random.shuffle(randomized_questions)

    last_attempt = QuizAttempt.query.filter_by(
        user_id=current_user.id,
        tutorial_id=tutorial.id
    ).order_by(QuizAttempt.created_at.desc()).first()
    practice_task = PRACTICE_TASKS.get(tutorial.slug)
    lesson_flow = get_lesson_flow(tutorial.slug)
    tutorial_language = None
    if tutorial.study_plan and tutorial.study_plan.language:
        tutorial_language = tutorial.study_plan.language
    uploaded_videos_query = TutorialVideo.query.filter_by(tutorial_id=tutorial.id)
    if tutorial_language:
        uploaded_videos_query = uploaded_videos_query.filter_by(language=tutorial_language)
    uploaded_videos = uploaded_videos_query.order_by(TutorialVideo.sort_order.asc(), TutorialVideo.created_at.asc()).all()
    uploaded_video_paths = [video.file_path for video in uploaded_videos if video.file_path]
    if uploaded_video_paths:
        lesson_flow = dict(lesson_flow or {})
        lesson_flow['title'] = lesson_flow.get('title') or tutorial.title
        lesson_flow['video_paths'] = uploaded_video_paths
        lesson_flow['video_path'] = uploaded_video_paths[0]
        lesson_flow['video_url'] = None
        lesson_flow['steps'] = lesson_flow.get('steps') or None
    lesson_note = LessonNote.query.filter_by(user_id=current_user.id, tutorial_id=tutorial.id).first()

    has_video = False
    if lesson_flow:
        has_video = bool(lesson_flow.get('video_paths') or lesson_flow.get('video_path') or lesson_flow.get('video_url'))

    return {
        'tutorial': tutorial,
        'tags': tags,
        'progress': progress,
        'rendered_content': rendered_content,
        'comments': comments,
        'quiz_questions': randomized_questions,
        'last_attempt': last_attempt,
        'progress_summary': progress_summary,
        'is_favorite': is_favorite,
        'prev_tutorial': prev_tutorial,
        'next_tutorial': next_tutorial,
        'practice_task': practice_task,
        'lesson_flow': lesson_flow,
        'lesson_note': lesson_note,
        'uploaded_videos': [video.to_dict() for video in uploaded_videos],
        'has_video': has_video,
        'written_endpoint': 'tutorial_written' if 'tutorial_written' in app.view_functions else 'tutorial_detail',
        'video_endpoint': 'tutorial_video' if 'tutorial_video' in app.view_functions else 'tutorial_detail'
    }

def get_locked_lesson_slug(tutorial):
    if not tutorial.study_plan_id or is_super_admin(current_user):
        return None
    plan_tutorials = Tutorial.query.filter_by(
        study_plan_id=tutorial.study_plan_id,
        is_published=True
    ).order_by(Tutorial.created_at.asc()).all()
    if not plan_tutorials:
        return None
    plan_ids = [item.id for item in plan_tutorials]
    completed_ids = set(
        prog.tutorial_id for prog in TutorialProgress.query.filter(
            TutorialProgress.user_id == current_user.id,
            TutorialProgress.status == 'completed',
            TutorialProgress.tutorial_id.in_(plan_ids)
        ).all()
    )
    current_index = next((i for i, item in enumerate(plan_tutorials) if item.id == tutorial.id), None)
    if current_index is None:
        return None
    for previous in plan_tutorials[:current_index]:
        if previous.id not in completed_ids:
            return previous.slug
    return None

@app.route('/tutorials/<slug>')
@login_required
def tutorial_detail(slug):
    tutorial = Tutorial.query.filter_by(slug=slug, is_published=True).first_or_404()
    locked_slug = get_locked_lesson_slug(tutorial)
    if locked_slug:
        flash('Complete the previous lesson first to unlock this one.', 'info')
        return redirect(url_for('tutorial_detail', slug=locked_slug))
    context = build_tutorial_context(slug)
    return render_template(
        'tutorial_choice.html',
        tutorial=context['tutorial'],
        has_video=context['has_video'],
        written_endpoint=context['written_endpoint'],
        video_endpoint=context['video_endpoint']
    )

@app.route('/tutorials/<slug>/written')
@login_required
def tutorial_written(slug):
    tutorial = Tutorial.query.filter_by(slug=slug, is_published=True).first_or_404()
    locked_slug = get_locked_lesson_slug(tutorial)
    if locked_slug:
        flash('Complete the previous lesson first to unlock this one.', 'info')
        return redirect(url_for('tutorial_detail', slug=locked_slug))
    context = build_tutorial_context(slug, increment_views=True)
    context['view_mode'] = 'written'
    return render_template('tutorial_detail.html', **context)

@app.route('/tutorials/<slug>/video')
@login_required
def tutorial_video(slug):
    tutorial = Tutorial.query.filter_by(slug=slug, is_published=True).first_or_404()
    locked_slug = get_locked_lesson_slug(tutorial)
    if locked_slug:
        flash('Complete the previous lesson first to unlock this one.', 'info')
        return redirect(url_for('tutorial_detail', slug=locked_slug))
    context = build_tutorial_context(slug, increment_views=True)
    lesson_flow = context.get('lesson_flow') or {}
    lesson_flow = dict(lesson_flow)
    lesson_flow['steps'] = None
    context['lesson_flow'] = lesson_flow
    context['practice_task'] = None
    context['view_mode'] = 'video'
    return render_template('tutorial_detail.html', **context)

@app.route('/tutorials/<slug>/complete', methods=['POST'])
@login_required
def complete_tutorial(slug):
    tutorial = Tutorial.query.filter_by(slug=slug, is_published=True).first_or_404()
    locked_slug = get_locked_lesson_slug(tutorial)
    if locked_slug:
        flash('Complete the previous lesson first to unlock this one.', 'error')
        return redirect(url_for('tutorial_detail', slug=locked_slug))

    enrollment = None
    if tutorial.study_plan_id:
        enrollment = Enrollment.query.filter_by(
            user_id=current_user.id,
            study_plan_id=tutorial.study_plan_id
        ).first()

    progress = TutorialProgress.query.filter_by(
        user_id=current_user.id,
        tutorial_id=tutorial.id
    ).first()
    if not progress:
        progress = TutorialProgress(user_id=current_user.id, tutorial_id=tutorial.id)
        db.session.add(progress)

    progress.enrollment_id = enrollment.id if enrollment else None
    progress.status = 'completed'
    progress.completed_at = datetime.utcnow()

    db.session.commit()
    flash('Tutorial marked as completed!', 'success')
    return redirect(url_for('tutorial_detail', slug=slug))

@app.route('/tutorials/<slug>/complete-json', methods=['POST'])
@login_required
def complete_tutorial_json(slug):
    tutorial = Tutorial.query.filter_by(slug=slug, is_published=True).first_or_404()
    locked_slug = get_locked_lesson_slug(tutorial)
    if locked_slug:
        return jsonify({'success': False, 'error': 'lesson_locked', 'redirect_slug': locked_slug}), 403

    enrollment = None
    if tutorial.study_plan_id:
        enrollment = Enrollment.query.filter_by(
            user_id=current_user.id,
            study_plan_id=tutorial.study_plan_id
        ).first()

    progress = TutorialProgress.query.filter_by(
        user_id=current_user.id,
        tutorial_id=tutorial.id
    ).first()
    if not progress:
        progress = TutorialProgress(user_id=current_user.id, tutorial_id=tutorial.id)
        db.session.add(progress)

    progress.enrollment_id = enrollment.id if enrollment else None
    progress.status = 'completed'
    progress.completed_at = datetime.utcnow()
    db.session.commit()

    next_slug = None
    if tutorial.study_plan_id:
        plan_tutorials = Tutorial.query.filter_by(
            study_plan_id=tutorial.study_plan_id,
            is_published=True
        ).order_by(Tutorial.created_at.asc()).all()
        for idx, item in enumerate(plan_tutorials):
            if item.id == tutorial.id and idx < len(plan_tutorials) - 1:
                next_slug = plan_tutorials[idx + 1].slug
                break

    return jsonify({'success': True, 'next_slug': next_slug})

@app.route('/tutorials/<slug>/favorite', methods=['POST'])
@login_required
def toggle_favorite(slug):
    tutorial = Tutorial.query.filter_by(slug=slug, is_published=True).first_or_404()
    favorite = Favorite.query.filter_by(user_id=current_user.id, tutorial_id=tutorial.id).first()
    if favorite:
        db.session.delete(favorite)
        db.session.commit()
        flash('Removed from favorites.', 'info')
    else:
        db.session.add(Favorite(user_id=current_user.id, tutorial_id=tutorial.id))
        db.session.commit()
        flash('Added to favorites.', 'success')
    return redirect(url_for('tutorial_detail', slug=slug))

@app.route('/favorites')
@login_required
def favorites():
    favorites_list = Favorite.query.filter_by(user_id=current_user.id).order_by(Favorite.created_at.desc()).all()
    tutorials = [fav.tutorial for fav in favorites_list]
    return render_template('favorites.html', tutorials=tutorials)

@app.route('/tutorials/<slug>/comments', methods=['POST'])
@login_required
def add_comment(slug):
    tutorial = Tutorial.query.filter_by(slug=slug, is_published=True).first_or_404()
    content = request.form.get('content', '').strip()
    if not content:
        flash('Comment cannot be empty.', 'error')
        return redirect(url_for('tutorial_detail', slug=slug))

    comment = Comment(
        user_id=current_user.id,
        tutorial_id=tutorial.id,
        content=content
    )
    db.session.add(comment)
    db.session.commit()
    flash('Comment added.', 'success')
    return redirect(url_for('tutorial_detail', slug=slug))

@app.route('/tutorials/<slug>/note', methods=['POST'])
@login_required
def save_lesson_note(slug):
    tutorial = Tutorial.query.filter_by(slug=slug, is_published=True).first_or_404()
    content = request.form.get('note', '').strip()
    if not content:
        flash('Note cannot be empty.', 'error')
        return redirect(url_for('tutorial_detail', slug=slug))

    note = LessonNote.query.filter_by(user_id=current_user.id, tutorial_id=tutorial.id).first()
    if not note:
        note = LessonNote(user_id=current_user.id, tutorial_id=tutorial.id, content=content)
        db.session.add(note)
    else:
        note.content = content
        note.updated_at = datetime.utcnow()
    db.session.commit()
    flash('Note saved!', 'success')
    return redirect(url_for('tutorial_detail', slug=slug))

@app.route('/notes')
@login_required
def my_notes():
    notes = LessonNote.query.filter_by(user_id=current_user.id).order_by(LessonNote.updated_at.desc()).all()
    return render_template('notes.html', notes=notes)

@app.route('/tutorials/<slug>/quiz', methods=['POST'])
@login_required
def submit_quiz(slug):
    tutorial = Tutorial.query.filter_by(slug=slug, is_published=True).first_or_404()
    questions = QuizQuestion.query.filter_by(tutorial_id=tutorial.id).all()
    if not questions:
        flash('No quiz available for this lesson.', 'error')
        return redirect(url_for('tutorial_detail', slug=slug))

    correct = 0
    total = len(questions)
    attempt = QuizAttempt(
        user_id=current_user.id,
        tutorial_id=tutorial.id,
        score=0,
        correct=0,
        total=total,
        passed=False
    )
    db.session.add(attempt)
    db.session.flush()

    enrollment = None
    if tutorial.study_plan_id:
        enrollment = Enrollment.query.filter_by(
            user_id=current_user.id,
            study_plan_id=tutorial.study_plan_id
        ).first()

    for question in questions:
        answer = request.form.get(f'q_{question.id}')
        if answer is not None and answer.isdigit():
            selected_index = int(answer)
            is_correct = selected_index == question.correct_index
        else:
            selected_index = -1
            is_correct = False
        if is_correct:
            correct += 1
        db.session.add(QuizAnswer(
            attempt_id=attempt.id,
            question_id=question.id,
            selected_index=selected_index,
            is_correct=is_correct
        ))

    score = int((correct / total) * 100) if total else 0
    attempt.correct = correct
    attempt.score = score
    attempt.passed = score >= 70
    if score >= 70:
        progress = TutorialProgress.query.filter_by(
            user_id=current_user.id,
            tutorial_id=tutorial.id
        ).first()
        if not progress:
            progress = TutorialProgress(user_id=current_user.id, tutorial_id=tutorial.id)
            db.session.add(progress)
        progress.enrollment_id = enrollment.id if enrollment else None
        progress.status = 'completed'
        progress.completed_at = datetime.utcnow()
        db.session.commit()
        flash(f'Quiz passed! Score: {score}%. Lesson marked complete.', 'success')
    else:
        db.session.commit()
        flash(f'Quiz score: {score}%. You need 70% to pass.', 'error')
    return redirect(url_for('quiz_attempt', slug=slug, attempt_id=attempt.id))

@app.route('/tutorials/<slug>/quiz-history')
@login_required
def quiz_history(slug):
    tutorial = Tutorial.query.filter_by(slug=slug, is_published=True).first_or_404()
    attempts = QuizAttempt.query.filter_by(
        user_id=current_user.id,
        tutorial_id=tutorial.id
    ).order_by(QuizAttempt.created_at.desc()).all()
    return render_template('quiz_history.html', tutorial=tutorial, attempts=attempts)

@app.route('/tutorials/<slug>/quiz-attempt/<int:attempt_id>')
@login_required
def quiz_attempt(slug, attempt_id):
    tutorial = Tutorial.query.filter_by(slug=slug, is_published=True).first_or_404()
    attempt = QuizAttempt.query.filter_by(
        id=attempt_id,
        user_id=current_user.id,
        tutorial_id=tutorial.id
    ).first_or_404()

    answers = QuizAnswer.query.filter_by(attempt_id=attempt.id).all()
    review_items = []
    for answer in answers:
        options = json.loads(answer.question.options_json) if answer.question.options_json else []
        review_items.append({
            'question': answer.question.question,
            'options': options,
            'selected_index': answer.selected_index,
            'correct_index': answer.question.correct_index,
            'is_correct': answer.is_correct
        })

    return render_template(
        'quiz_result.html',
        tutorial=tutorial,
        attempt=attempt,
        review_items=review_items
    )

@app.route('/tutorials/<slug>/download')
@login_required
def download_tutorial(slug):
    tutorial = Tutorial.query.filter_by(slug=slug, is_published=True).first_or_404()
    content = tutorial.content or ''
    data = content.encode('utf-8')
    filename = f"{tutorial.slug}.md"
    return send_file(
        io.BytesIO(data),
        mimetype='text/markdown',
        as_attachment=True,
        download_name=filename
    )

@app.route('/tutorials/download-bundle')
@login_required
def download_tutorial_bundle():
    tutorials = Tutorial.query.filter_by(is_published=True).order_by(Tutorial.created_at.asc()).all()
    if not tutorials:
        flash('No tutorials available to download.', 'error')
        return redirect(url_for('get_tutorials'))

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as zipf:
        for tutorial in tutorials:
            content = tutorial.content or ''
            header = f"# {tutorial.title}\n\n{tutorial.description or ''}\n\n"
            data = (header + content).encode('utf-8')
            filename = f"{tutorial.slug}.md"
            zipf.writestr(filename, data)

    buffer.seek(0)
    return send_file(
        buffer,
        mimetype='application/zip',
        as_attachment=True,
        download_name='osar-tech-tutorials.zip'
    )

def resolve_tags_from_payload(data):
    tags = []
    if 'tag_ids' in data:
        tag_ids = data.get('tag_ids')
        if isinstance(tag_ids, str):
            tag_ids = [item for item in re.split(r'[,\\s]+', tag_ids) if item]
        tag_ids = [int(tag_id) for tag_id in tag_ids] if isinstance(tag_ids, list) else []
        if tag_ids:
            tags = Tag.query.filter(Tag.id.in_(tag_ids)).all()
    elif 'tags' in data:
        tag_names = data.get('tags')
        if isinstance(tag_names, str):
            tag_names = [tag.strip() for tag in tag_names.split(',') if tag.strip()]
        if isinstance(tag_names, list):
            for name in tag_names:
                tag = Tag.query.filter_by(name=name).first()
                if not tag:
                    tag = Tag(name=name, slug=slugify(name))
                    db.session.add(tag)
                tags.append(tag)
    return tags

# Admin dashboard and CRUD
def build_admin_dashboard_data():
    now = datetime.utcnow()
    last_7_days = now - timedelta(days=7)

    users_count = User.query.count()
    active_users_count = User.query.filter_by(is_active=True).count()
    categories_count = Category.query.count()
    tutorials_count = Tutorial.query.count()
    published_tutorials = Tutorial.query.filter_by(is_published=True).count()
    draft_tutorials = Tutorial.query.filter_by(is_published=False).count()
    tags_count = Tag.query.count()
    enrollments_count = Enrollment.query.count()
    active_enrollments = Enrollment.query.filter_by(status='active').count()
    unread_notifications = Notification.query.filter_by(is_read=False).count()

    new_users_7d = User.query.filter(User.created_at >= last_7_days).count()
    new_enrollments_7d = Enrollment.query.filter(Enrollment.enrolled_at >= last_7_days).count()
    completions_7d = TutorialProgress.query.filter(
        TutorialProgress.completed_at.isnot(None),
        TutorialProgress.completed_at >= last_7_days
    ).count()
    quiz_attempts_total = QuizAttempt.query.count()
    quiz_passed_total = QuizAttempt.query.filter_by(passed=True).count()
    avg_quiz_score = db.session.query(func.avg(QuizAttempt.score)).scalar() or 0
    progress_rows = TutorialProgress.query.count()
    progress_completed = TutorialProgress.query.filter_by(status='completed').count()
    completion_rate = round((progress_completed / progress_rows) * 100, 1) if progress_rows else 0.0
    quiz_pass_rate = round((quiz_passed_total / quiz_attempts_total) * 100, 1) if quiz_attempts_total else 0.0

    recent_tutorials = Tutorial.query.order_by(Tutorial.created_at.desc()).limit(5).all()
    recent_enrollments = Enrollment.query.order_by(Enrollment.enrolled_at.desc()).limit(5).all()
    recent_users = User.query.order_by(User.created_at.desc()).limit(5).all()
    top_tutorials = Tutorial.query.order_by(Tutorial.views.desc(), Tutorial.created_at.desc()).limit(5).all()

    recent_completions = TutorialProgress.query.filter(
        TutorialProgress.completed_at.isnot(None)
    ).order_by(TutorialProgress.completed_at.desc()).limit(5).all()

    tutorial_progress_rows = TutorialProgress.query.all()
    tutorial_stats = {}
    for row in tutorial_progress_rows:
        stats = tutorial_stats.setdefault(row.tutorial_id, {'started': 0, 'completed': 0})
        stats['started'] += 1
        if row.status == 'completed':
            stats['completed'] += 1
    tutorial_map = {tut.id: tut for tut in Tutorial.query.filter(Tutorial.id.in_(tutorial_stats.keys())).all()} if tutorial_stats else {}
    low_completion_tutorials = []
    for tutorial_id, stats in tutorial_stats.items():
        started = stats['started']
        completed = stats['completed']
        if started < 2:
            continue
        percent = round((completed / started) * 100, 1) if started else 0.0
        tutorial = tutorial_map.get(tutorial_id)
        if not tutorial:
            continue
        low_completion_tutorials.append({
            'id': tutorial.id,
            'title': tutorial.title,
            'started': started,
            'completed': completed,
            'completion_percent': percent
        })
    low_completion_tutorials = sorted(
        low_completion_tutorials,
        key=lambda item: (item['completion_percent'], -item['started'])
    )[:5]

    activity_items = []
    for user in recent_users:
        activity_items.append({
            'timestamp': user.created_at,
            'label': f'New user registered: {user.username}',
            'meta': user.email
        })
    for tutorial in recent_tutorials:
        status = 'Published' if tutorial.is_published else 'Draft created'
        activity_items.append({
            'timestamp': tutorial.created_at,
            'label': f'{status}: {tutorial.title}',
            'meta': tutorial.author
        })
    for enrollment in recent_enrollments:
        user_label = enrollment.user.username if enrollment.user else f'User {enrollment.user_id}'
        plan_label = enrollment.study_plan.name if enrollment.study_plan else 'Study plan'
        activity_items.append({
            'timestamp': enrollment.enrolled_at,
            'label': f'Enrollment: {user_label} in {plan_label}',
            'meta': enrollment.language
        })
    for completion in recent_completions:
        user_label = completion.user.username if completion.user else f'User {completion.user_id}'
        tutorial_label = completion.tutorial.title if completion.tutorial else f'Tutorial {completion.tutorial_id}'
        activity_items.append({
            'timestamp': completion.completed_at,
            'label': f'Completed: {user_label} finished {tutorial_label}',
            'meta': completion.status
        })
    activity_items = sorted(
        activity_items,
        key=lambda item: item.get('timestamp') or now,
        reverse=True
    )[:10]

    return {
        'counts': {
            'users': users_count,
            'active_users': active_users_count,
            'categories': categories_count,
            'tutorials': tutorials_count,
            'published_tutorials': published_tutorials,
            'draft_tutorials': draft_tutorials,
            'tags': tags_count,
            'enrollments': enrollments_count,
            'active_enrollments': active_enrollments,
            'unread_notifications': unread_notifications
        },
        'highlights': {
            'new_users_7d': new_users_7d,
            'new_enrollments_7d': new_enrollments_7d,
            'completions_7d': completions_7d
        },
        'analytics': {
            'completion_rate': completion_rate,
            'avg_quiz_score': round(float(avg_quiz_score), 1) if avg_quiz_score else 0.0,
            'quiz_pass_rate': quiz_pass_rate
        },
        'recent': {
            'tutorials': [
                {
                    'id': tut.id,
                    'title': tut.title,
                    'created_at': tut.created_at.strftime('%Y-%m-%d %H:%M:%S'),
                    'is_published': tut.is_published
                } for tut in recent_tutorials
            ],
            'enrollments': [
                {
                    'id': enr.id,
                    'user_id': enr.user_id,
                    'study_plan': enr.study_plan.name if enr.study_plan else None,
                    'language': enr.language,
                    'enrolled_at': enr.enrolled_at.strftime('%Y-%m-%d %H:%M:%S'),
                    'status': enr.status
                } for enr in recent_enrollments
            ],
            'users': [
                {
                    'id': user.id,
                    'username': user.username,
                    'email': user.email,
                    'created_at': user.created_at.strftime('%Y-%m-%d %H:%M:%S')
                } for user in recent_users
            ]
        },
        'users': [
            {
                'id': user.id,
                'username': user.username,
                'email': user.email,
                'is_super_admin': is_super_admin(user),
                'is_active': user.is_active,
                'created_at': user.created_at.strftime('%Y-%m-%d %H:%M:%S')
            } for user in User.query.order_by(User.created_at.desc()).limit(10).all()
        ],
        'activity': [
            {
                'label': item['label'],
                'meta': item['meta'],
                'timestamp': item['timestamp'].strftime('%Y-%m-%d %H:%M:%S') if item['timestamp'] else None
            } for item in activity_items
        ],
        'top_tutorials': [
            {
                'id': tut.id,
                'title': tut.title,
                'views': tut.views,
                'created_at': tut.created_at.strftime('%Y-%m-%d %H:%M:%S')
            } for tut in top_tutorials
        ],
        'low_completion_tutorials': low_completion_tutorials
    }

@app.route('/admin')
@admin_required
def admin_dashboard():
    return jsonify(build_admin_dashboard_data())

@app.route('/admin/dashboard')
@admin_required
def admin_dashboard_view():
    data = build_admin_dashboard_data()
    return render_template('admin_dashboard.html', data=data)

@app.route('/admin/users', methods=['GET'])
@admin_required
def admin_users():
    users = User.query.order_by(User.created_at.desc()).all()
    return jsonify({'users': [
        {
            'id': user.id,
            'username': user.username,
            'email': user.email,
            'is_super_admin': is_super_admin(user),
            'is_active': user.is_active,
            'created_at': user.created_at.strftime('%Y-%m-%d %H:%M:%S')
        } for user in users
    ]})

@app.route('/admin/users/<int:user_id>/toggle-admin', methods=['POST'])
@admin_required
def admin_toggle_admin(user_id):
    return jsonify({'error': 'admin role is reserved for the super admin only'}), 403

@app.route('/admin/users/<int:user_id>/toggle-active', methods=['POST'])
@admin_required
def admin_toggle_active(user_id):
    user = User.query.get_or_404(user_id)
    if user.id == current_user.id:
        return jsonify({'error': 'cannot deactivate your own account'}), 400
    user.is_active = not user.is_active
    db.session.commit()
    return redirect(url_for('admin_dashboard_view'))

@app.route('/admin/categories', methods=['GET', 'POST'])
@admin_required
def admin_categories():
    if request.method == 'GET':
        categories = Category.query.order_by(Category.created_at.desc()).all()
        return jsonify({'categories': [cat.to_dict() for cat in categories]})

    data = get_payload()
    name = data.get('name')
    if not name:
        return jsonify({'error': 'name is required'}), 400
    slug = data.get('slug') or slugify(name)
    if Category.query.filter_by(slug=slug).first():
        return jsonify({'error': 'category slug already exists'}), 409

    category = Category(
        name=name,
        description=data.get('description'),
        icon=data.get('icon'),
        slug=slug
    )
    db.session.add(category)
    db.session.commit()
    return jsonify({'category': category.to_dict()}), 201

@app.route('/admin/categories/<int:category_id>', methods=['GET', 'PUT', 'DELETE'])
@admin_required
def admin_category_detail(category_id):
    category = Category.query.get_or_404(category_id)

    if request.method == 'GET':
        return jsonify({'category': category.to_dict()})

    if request.method == 'DELETE':
        db.session.delete(category)
        db.session.commit()
        return jsonify({'message': 'category deleted'})

    data = get_payload()
    if 'name' in data:
        category.name = data.get('name')
    if 'description' in data:
        category.description = data.get('description')
    if 'icon' in data:
        category.icon = data.get('icon')
    if 'slug' in data or 'name' in data:
        new_slug = data.get('slug') or slugify(category.name)
        existing = Category.query.filter_by(slug=new_slug).first()
        if existing and existing.id != category.id:
            return jsonify({'error': 'category slug already exists'}), 409
        category.slug = new_slug

    db.session.commit()
    return jsonify({'category': category.to_dict()})

@app.route('/admin/tags', methods=['GET', 'POST'])
@admin_required
def admin_tags():
    if request.method == 'GET':
        tags = Tag.query.order_by(Tag.name.asc()).all()
        return jsonify({'tags': [tag.to_dict() for tag in tags]})

    data = get_payload()
    name = data.get('name')
    if not name:
        return jsonify({'error': 'name is required'}), 400
    slug = data.get('slug') or slugify(name)
    if Tag.query.filter_by(slug=slug).first():
        return jsonify({'error': 'tag slug already exists'}), 409

    tag = Tag(name=name, slug=slug)
    db.session.add(tag)
    db.session.commit()
    return jsonify({'tag': tag.to_dict()}), 201

@app.route('/admin/tags/<int:tag_id>', methods=['GET', 'PUT', 'DELETE'])
@admin_required
def admin_tag_detail(tag_id):
    tag = Tag.query.get_or_404(tag_id)

    if request.method == 'GET':
        return jsonify({'tag': tag.to_dict()})

    if request.method == 'DELETE':
        db.session.delete(tag)
        db.session.commit()
        return jsonify({'message': 'tag deleted'})

    data = get_payload()
    if 'name' in data:
        tag.name = data.get('name')
    if 'slug' in data or 'name' in data:
        new_slug = data.get('slug') or slugify(tag.name)
        existing = Tag.query.filter_by(slug=new_slug).first()
        if existing and existing.id != tag.id:
            return jsonify({'error': 'tag slug already exists'}), 409
        tag.slug = new_slug

    db.session.commit()
    return jsonify({'tag': tag.to_dict()})

@app.route('/admin/tutorials', methods=['GET', 'POST'])
@admin_required
def admin_tutorials():
    if request.method == 'GET':
        tutorials = Tutorial.query.order_by(Tutorial.created_at.desc()).all()
        return jsonify({'tutorials': [tut.to_dict() for tut in tutorials]})

    data = get_payload()
    title = data.get('title')
    category_id = data.get('category_id')
    if not title or not category_id:
        return jsonify({'error': 'title and category_id are required'}), 400

    slug = data.get('slug') or slugify(title)
    if Tutorial.query.filter_by(slug=slug).first():
        return jsonify({'error': 'tutorial slug already exists'}), 409

    tutorial = Tutorial(
        title=title,
        slug=slug,
        description=data.get('description'),
        content=data.get('content'),
        thumbnail=data.get('thumbnail'),
        author=data.get('author') or current_user.username,
        difficulty=data.get('difficulty'),
        duration=data.get('duration'),
        is_published=parse_bool(data.get('is_published'), False),
        category_id=int(category_id),
        study_plan_id=data.get('study_plan_id')
    )
    tags = resolve_tags_from_payload(data)
    if tags:
        tutorial.tags = tags

    db.session.add(tutorial)
    db.session.commit()
    notify_users_for_tutorial(tutorial)
    db.session.commit()
    return jsonify({'tutorial': tutorial.to_dict()}), 201

@app.route('/admin/tutorials/<int:tutorial_id>', methods=['GET', 'PUT', 'DELETE'])
@admin_required
def admin_tutorial_detail(tutorial_id):
    tutorial = Tutorial.query.get_or_404(tutorial_id)

    if request.method == 'GET':
        return jsonify({'tutorial': tutorial.to_dict()})

    if request.method == 'DELETE':
        db.session.delete(tutorial)
        db.session.commit()
        return jsonify({'message': 'tutorial deleted'})

    data = get_payload()
    was_published = tutorial.is_published

    if 'title' in data:
        tutorial.title = data.get('title')
    if 'description' in data:
        tutorial.description = data.get('description')
    if 'content' in data:
        tutorial.content = data.get('content')
    if 'thumbnail' in data:
        tutorial.thumbnail = data.get('thumbnail')
    if 'author' in data:
        tutorial.author = data.get('author')
    if 'difficulty' in data:
        tutorial.difficulty = data.get('difficulty')
    if 'duration' in data:
        tutorial.duration = data.get('duration')
    if 'category_id' in data:
        tutorial.category_id = int(data.get('category_id'))
    if 'study_plan_id' in data:
        tutorial.study_plan_id = data.get('study_plan_id')
    if 'is_published' in data:
        tutorial.is_published = parse_bool(data.get('is_published'), tutorial.is_published)
    if 'slug' in data or 'title' in data:
        new_slug = data.get('slug') or slugify(tutorial.title)
        existing = Tutorial.query.filter_by(slug=new_slug).first()
        if existing and existing.id != tutorial.id:
            return jsonify({'error': 'tutorial slug already exists'}), 409
        tutorial.slug = new_slug

    tags = resolve_tags_from_payload(data)
    if tags or 'tag_ids' in data or 'tags' in data:
        tutorial.tags = tags

    db.session.commit()
    if not was_published and tutorial.is_published:
        notify_users_for_tutorial(tutorial)
        db.session.commit()
    return jsonify({'tutorial': tutorial.to_dict()})

@app.route('/admin/videos', methods=['GET', 'POST'])
@admin_required
def admin_videos():
    if request.method == 'POST':
        tutorial_id = request.form.get('tutorial_id')
        title = (request.form.get('title') or '').strip()
        sort_order = request.form.get('sort_order') or 0
        language = (request.form.get('language') or '').strip()
        file = request.files.get('video_file')

        try:
            tutorial_id_int = parse_int(tutorial_id, field_name='tutorial_id', minimum=1)
            sort_order_int = parse_optional_int(sort_order, field_name='sort_order', minimum=0, default=0)
        except ValueError as exc:
            flash(str(exc), 'error')
            return redirect(url_for('admin_videos'))
        tutorial = Tutorial.query.get_or_404(tutorial_id_int)
        if not language:
            language = tutorial.study_plan.language if tutorial.study_plan else 'General'
        if not file or not file.filename:
            flash('Video file is required.', 'error')
            return redirect(url_for('admin_videos'))
        if not allowed_video_file(file.filename):
            flash('Unsupported video type. Use mp4, webm, ogg, mov, or m4v.', 'error')
            return redirect(url_for('admin_videos'))
        if not is_valid_video_upload(file):
            flash('Uploaded file content is not a valid video format.', 'error')
            return redirect(url_for('admin_videos'))

        os.makedirs(app.config['VIDEO_UPLOAD_FOLDER'], exist_ok=True)
        filename = secure_filename(file.filename)
        unique_name = f"tut-{tutorial.id}-{uuid.uuid4().hex[:10]}-{filename}"
        absolute_path = os.path.join(app.config['VIDEO_UPLOAD_FOLDER'], unique_name)
        file.save(absolute_path)
        relative_path = os.path.join('uploads', 'videos', unique_name).replace('\\', '/')
        if not is_valid_video_file_path(absolute_path):
            if os.path.exists(absolute_path):
                os.remove(absolute_path)
            flash('Uploaded file failed video verification.', 'error')
            return redirect(url_for('admin_videos'))

        create_tutorial_video_record(tutorial, relative_path, title, language, sort_order_int)
        flash('Video uploaded successfully.', 'success')
        return redirect(url_for('admin_videos', language=language))

    selected_language = (request.args.get('language') or '').strip()
    tutorials_query = Tutorial.query.filter_by(is_published=True).order_by(Tutorial.created_at.asc())
    if selected_language:
        tutorials_query = tutorials_query.join(StudyPlan, isouter=True).filter(StudyPlan.language.ilike(selected_language))
    tutorials = tutorials_query.all()

    languages = sorted({plan.language for plan in StudyPlan.query.all() if plan.language})
    videos_query = TutorialVideo.query.join(Tutorial).order_by(TutorialVideo.created_at.desc())
    if selected_language:
        videos_query = videos_query.filter(TutorialVideo.language.ilike(selected_language))
    videos = videos_query.limit(100).all()

    return render_template(
        'admin_videos.html',
        tutorials=tutorials,
        videos=videos,
        languages=languages,
        selected_language=selected_language,
        chunk_size_bytes=app.config['VIDEO_CHUNK_SIZE_BYTES'],
        chunk_upload_url=url_for('admin_upload_video_chunk'),
        chunk_complete_url=url_for('admin_complete_video_chunk')
    )

@app.route('/admin/videos/chunk', methods=['POST'])
@admin_required
def admin_upload_video_chunk():
    upload_id = (request.form.get('upload_id') or '').strip()
    chunk_index = request.form.get('chunk_index')
    total_chunks = request.form.get('total_chunks')
    filename = (request.form.get('filename') or '').strip()
    chunk_file = request.files.get('chunk')

    if not upload_id or chunk_index is None or total_chunks is None or not filename:
        return jsonify({'error': 'missing chunk metadata'}), 400
    if not allowed_video_file(filename):
        return jsonify({'error': 'unsupported file type'}), 400
    if not chunk_file:
        return jsonify({'error': 'chunk file missing'}), 400
    try:
        chunk_index_int = parse_int(chunk_index, field_name='chunk_index', minimum=0)
        total_chunks_int = parse_int(total_chunks, field_name='total_chunks', minimum=1)
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400
    if chunk_index_int >= total_chunks_int:
        return jsonify({'error': 'chunk range invalid'}), 400

    safe_upload_id = secure_filename(upload_id)
    if not safe_upload_id:
        return jsonify({'error': 'invalid upload_id'}), 400
    chunk_dir = os.path.join(app.config['VIDEO_CHUNK_FOLDER'], safe_upload_id)
    os.makedirs(chunk_dir, exist_ok=True)
    chunk_path = os.path.join(chunk_dir, f'chunk-{chunk_index_int:06d}.part')
    chunk_file.save(chunk_path)

    return jsonify({'success': True, 'chunk_index': chunk_index_int})

@app.route('/admin/videos/chunk/complete', methods=['POST'])
@admin_required
def admin_complete_video_chunk():
    tutorial_id = request.form.get('tutorial_id')
    title = (request.form.get('title') or '').strip()
    sort_order = request.form.get('sort_order') or 0
    language = (request.form.get('language') or '').strip()
    upload_id = (request.form.get('upload_id') or '').strip()
    filename = (request.form.get('filename') or '').strip()
    total_chunks = request.form.get('total_chunks')

    if not tutorial_id or not upload_id or not filename or total_chunks is None:
        return jsonify({'error': 'missing completion metadata'}), 400
    try:
        tutorial_id_int = parse_int(tutorial_id, field_name='tutorial_id', minimum=1)
    except ValueError:
        return jsonify({'error': 'invalid tutorial_id'}), 400
    try:
        total_chunks_int = parse_int(total_chunks, field_name='total_chunks', minimum=1)
    except ValueError:
        return jsonify({'error': 'invalid total_chunks'}), 400
    try:
        sort_order_int = parse_optional_int(sort_order, field_name='sort_order', minimum=0, default=0)
    except ValueError:
        return jsonify({'error': 'invalid sort_order'}), 400
    if not allowed_video_file(filename):
        return jsonify({'error': 'unsupported file type'}), 400

    tutorial = Tutorial.query.get_or_404(tutorial_id_int)
    if not language:
        language = tutorial.study_plan.language if tutorial.study_plan else 'General'

    safe_upload_id = secure_filename(upload_id)
    if not safe_upload_id:
        return jsonify({'error': 'invalid upload_id'}), 400
    chunk_dir = os.path.join(app.config['VIDEO_CHUNK_FOLDER'], safe_upload_id)
    if not os.path.isdir(chunk_dir):
        return jsonify({'error': 'upload session not found'}), 404

    os.makedirs(app.config['VIDEO_UPLOAD_FOLDER'], exist_ok=True)
    safe_name = secure_filename(filename)
    unique_name = f"tut-{tutorial.id}-{uuid.uuid4().hex[:10]}-{safe_name}"
    absolute_path = os.path.join(app.config['VIDEO_UPLOAD_FOLDER'], unique_name)
    relative_path = os.path.join('uploads', 'videos', unique_name).replace('\\', '/')

    try:
        with open(absolute_path, 'wb') as merged:
            for idx in range(total_chunks_int):
                chunk_path = os.path.join(chunk_dir, f'chunk-{idx:06d}.part')
                if not os.path.exists(chunk_path):
                    raise FileNotFoundError(f'missing chunk {idx}')
                with open(chunk_path, 'rb') as chunk_stream:
                    shutil.copyfileobj(chunk_stream, merged)
    except FileNotFoundError as exc:
        if os.path.exists(absolute_path):
            os.remove(absolute_path)
        return jsonify({'error': str(exc)}), 400
    finally:
        shutil.rmtree(chunk_dir, ignore_errors=True)

    if not is_valid_video_file_path(absolute_path):
        if os.path.exists(absolute_path):
            os.remove(absolute_path)
        return jsonify({'error': 'merged file is not a valid video format'}), 400

    video = create_tutorial_video_record(tutorial, relative_path, title, language, sort_order_int)
    return jsonify({'success': True, 'video': video.to_dict()})

@app.route('/admin/videos/<int:video_id>/delete', methods=['POST'])
@admin_required
def admin_delete_video(video_id):
    video = TutorialVideo.query.get_or_404(video_id)
    absolute_path = os.path.join(app.static_folder, video.file_path.replace('/', os.sep))
    if os.path.exists(absolute_path):
        try:
            os.remove(absolute_path)
        except OSError:
            pass
    db.session.delete(video)
    db.session.commit()
    flash('Video deleted.', 'info')
    return redirect(url_for('admin_videos', language=video.language))

# Enrollment routes
@app.route('/enroll/<language>')
@login_required
def enroll_language(language):
    """Start enrollment process - show personal info form"""
    # Check if user already has a profile
    if current_user.student_profile:
        # Already has profile, go to study plan selection
        session['enroll_language'] = language
        return redirect(url_for('select_study_plan', language=language))
    
    # Show the personal info form
    return render_template('enroll_profile.html', language=language)

@app.route('/enroll/profile', methods=['POST'])
@login_required
def submit_profile():
    """Handle personal info form submission"""
    name = request.form.get('name')
    age = request.form.get('age')
    date_of_birth = request.form.get('date_of_birth')
    language = request.form.get('language')
    
    # Validate
    if not name or not age or not date_of_birth:
        flash('All fields are required', 'error')
        return redirect(url_for('enroll_language', language=language))
    
    try:
        age = int(age)
        if age < 1 or age > 150:
            flash('Please enter a valid age', 'error')
            return redirect(url_for('enroll_language', language=language))
    except ValueError:
        flash('Age must be a number', 'error')
        return redirect(url_for('enroll_language', language=language))
    
    # Parse date
    try:
        dob = datetime.strptime(date_of_birth, '%Y-%m-%d').date()
    except ValueError:
        flash('Please enter a valid date (YYYY-MM-DD)', 'error')
        return redirect(url_for('enroll_language', language=language))
    
    # Create or update student profile
    if current_user.student_profile:
        current_user.student_profile.name = name
        current_user.student_profile.age = age
        current_user.student_profile.date_of_birth = dob
    else:
        profile = StudentProfile(
            user_id=current_user.id,
            name=name,
            age=age,
            date_of_birth=dob
        )
        db.session.add(profile)
    
    db.session.commit()
    
    # Store language in session and go to study plan selection
    session['enroll_language'] = language
    flash('Profile saved! Now select your study plan.', 'success')
    return redirect(url_for('select_study_plan', language=language))

@app.route('/study-plans/<language>')
@login_required
def select_study_plan(language):
    """Show study plan options for the selected language"""
    # Check if user has profile
    if not current_user.student_profile:
        flash('Please complete your profile first', 'error')
        return redirect(url_for('enroll_language', language=language))
    
    # Get study plans for this language
    plans = StudyPlan.query.filter_by(language=language).all()
    
    # If no plans exist, create default ones
    if not plans:
        plans = create_default_study_plans(language)
    
    return render_template('study_plans.html', language=language, plans=plans)

@app.route('/enroll/plan/<int:plan_id>')
@login_required
def enroll_study_plan(plan_id):
    """Enroll user in a study plan"""
    language = session.get('enroll_language')
    
    if not language:
        flash('Please select a language first', 'error')
        return redirect(url_for('index'))
    
    # Get the study plan
    plan = StudyPlan.query.get(plan_id)
    if not plan:
        flash('Study plan not found', 'error')
        return redirect(url_for('select_study_plan', language=language))
    
    # Create enrollment
    enrollment = Enrollment(
        user_id=current_user.id,
        study_plan_id=plan.id,
        language=language,
        status='active'
    )
    db.session.add(enrollment)
    db.session.commit()

    create_notification(
        user_id=current_user.id,
        message=f'Enrollment confirmed: {plan.name}',
        link='/my-enrollments'
    )
    db.session.commit()
    
    # Clear session
    session.pop('enroll_language', None)
    
    flash(f'Successfully enrolled in {plan.name}!', 'success')
    return redirect(url_for('my_enrollments'))

@app.route('/my-enrollments')
@login_required
def my_enrollments():
    """Show user's enrollments"""
    enrollments = Enrollment.query.filter_by(user_id=current_user.id).all()
    return render_template('my_enrollments.html', enrollments=enrollments)

@app.route('/practice')
@login_required
def practice():
    return render_template('practice.html')

def calculate_streak(completed_dates):
    if not completed_dates:
        return 0
    date_set = set(completed_dates)
    streak = 0
    current_day = datetime.utcnow().date()
    while current_day in date_set:
        streak += 1
        current_day -= timedelta(days=1)
    return streak

@app.route('/progress', methods=['GET'])
@login_required
def progress_overview():
    enrollments = Enrollment.query.filter_by(user_id=current_user.id).all()
    if not enrollments:
        return jsonify({'enrollments': [], 'message': 'No enrollments found'}), 200

    summary = []
    for enrollment in enrollments:
        plan_tutorials = enrollment.study_plan.tutorials if enrollment.study_plan else []
        tutorial_ids = [tut.id for tut in plan_tutorials]
        completed_ids = set()
        if tutorial_ids:
            completed_ids = set(
                prog.tutorial_id for prog in TutorialProgress.query.filter(
                    TutorialProgress.user_id == current_user.id,
                    TutorialProgress.status == 'completed',
                    TutorialProgress.tutorial_id.in_(tutorial_ids)
                ).all()
            )
        total = len(tutorial_ids)
        completed = len(completed_ids)
        percent = int((completed / total) * 100) if total else 0
        summary.append({
            'enrollment_id': enrollment.id,
            'study_plan': enrollment.study_plan.name if enrollment.study_plan else None,
            'language': enrollment.language,
            'completed': completed,
            'total': total,
            'percent': percent
        })

    return jsonify({'enrollments': summary})

@app.route('/progress/<int:tutorial_id>', methods=['POST'])
@login_required
def update_progress(tutorial_id):
    tutorial = Tutorial.query.get_or_404(tutorial_id)
    data = get_payload()
    status = data.get('status') or 'completed'
    enrollment_id = data.get('enrollment_id')
    locked_slug = get_locked_lesson_slug(tutorial)
    if locked_slug and status == 'completed':
        return jsonify({'error': 'lesson_locked', 'redirect_slug': locked_slug}), 403

    enrollment = None
    if enrollment_id:
        enrollment = Enrollment.query.filter_by(id=enrollment_id, user_id=current_user.id).first()
    if not enrollment and tutorial.study_plan_id:
        enrollment = Enrollment.query.filter_by(
            user_id=current_user.id,
            study_plan_id=tutorial.study_plan_id
        ).first()

    progress = TutorialProgress.query.filter_by(
        user_id=current_user.id,
        tutorial_id=tutorial.id
    ).first()
    if not progress:
        progress = TutorialProgress(user_id=current_user.id, tutorial_id=tutorial.id)
        db.session.add(progress)

    progress.enrollment_id = enrollment.id if enrollment else None
    progress.status = status
    if status == 'completed':
        progress.completed_at = datetime.utcnow()

    db.session.commit()
    return jsonify({'progress': progress.to_dict()})

@app.route('/dashboard')
@login_required
def student_dashboard():
    enrollment = Enrollment.query.filter_by(user_id=current_user.id, status='active').first()
    if not enrollment:
        return jsonify({'message': 'No active enrollment found. Enroll in a study plan to get started.'}), 200

    plan_tutorials = Tutorial.query.filter_by(
        study_plan_id=enrollment.study_plan_id,
        is_published=True
    ).order_by(Tutorial.created_at.asc()).all()
    tutorial_ids = [tut.id for tut in plan_tutorials]
    completed_ids = set()
    if tutorial_ids:
        completed_ids = set(
            prog.tutorial_id for prog in TutorialProgress.query.filter(
                TutorialProgress.user_id == current_user.id,
                TutorialProgress.status == 'completed',
                TutorialProgress.tutorial_id.in_(tutorial_ids)
            ).all()
        )

    next_tutorial = None
    for tut in plan_tutorials:
        if tut.id not in completed_ids:
            next_tutorial = tut
            break

    completed_dates = [
        prog.completed_at.date()
        for prog in TutorialProgress.query.filter(
            TutorialProgress.user_id == current_user.id,
            TutorialProgress.completed_at.isnot(None)
        ).all()
    ]
    streak = calculate_streak(completed_dates)

    recommendations_query = Tutorial.query.filter(Tutorial.is_published == True)
    if enrollment.study_plan_id:
        recommendations_query = recommendations_query.filter_by(study_plan_id=enrollment.study_plan_id)
    if completed_ids:
        recommendations_query = recommendations_query.filter(~Tutorial.id.in_(completed_ids))
    recommendations = recommendations_query.order_by(
        Tutorial.views.desc(),
        Tutorial.created_at.desc()
    ).limit(3).all()

    total = len(tutorial_ids)
    completed = len(completed_ids)
    percent = int((completed / total) * 100) if total else 0

    return jsonify({
        'enrollment_id': enrollment.id,
        'study_plan': enrollment.study_plan.name if enrollment.study_plan else None,
        'progress': {
            'completed': completed,
            'total': total,
            'percent': percent
        },
        'next_tutorial': next_tutorial.to_dict() if next_tutorial else None,
        'streak_days': streak,
        'recommendations': [tut.to_dict() for tut in recommendations]
    })

def create_default_study_plans(language):
    """Create default study plans for a language"""
    plans = []
    
    if language.lower() == 'python':
        plans = [
            StudyPlan(
                name='Python Fundamentals',
                description='Learn the basics of Python programming including variables, loops, functions, and basic data structures.',
                duration='2 weeks',
                difficulty='Beginner',
                language='Python'
            ),
            StudyPlan(
                name='Python Intermediate',
                description='Advance your Python skills with OOP, file handling, error handling, and working with modules.',
                duration='3 weeks',
                difficulty='Intermediate',
                language='Python'
            ),
            StudyPlan(
                name='Python Advanced',
                description='Master advanced Python concepts including decorators, generators, context managers, and testing.',
                duration='4 weeks',
                difficulty='Advanced',
                language='Python'
            )
        ]
    elif language.lower() == 'javascript':
        plans = [
            StudyPlan(
                name='JavaScript Basics',
                description='Learn JavaScript fundamentals including variables, functions, DOM manipulation, and events.',
                duration='2 weeks',
                difficulty='Beginner',
                language='JavaScript'
            ),
            StudyPlan(
                name='Modern JavaScript',
                description='Master ES6+, async/await, promises, and modern JavaScript frameworks introduction.',
                duration='3 weeks',
                difficulty='Intermediate',
                language='JavaScript'
            )
        ]
    else:
        # Generic plans for other languages
        plans = [
            StudyPlan(
                name=f'{language} Beginner',
                description=f'Learn the basics of {language} programming.',
                duration='4 weeks',
                difficulty='Beginner',
                language=language
            ),
            StudyPlan(
                name=f'{language} Advanced',
                description=f'Advanced {language} programming concepts.',
                duration='6 weeks',
                difficulty='Advanced',
                language=language
            )
        ]
    
    for plan in plans:
        db.session.add(plan)
    db.session.commit()
    
    return plans

def create_python_beginner_curriculum():
    """Create a full beginner Python curriculum with projects."""
    category = Category.query.filter_by(slug='python-programming').first()
    if not category:
        category = Category(
            name='Python Programming',
            description='Learn Python programming from scratch',
            icon='Python',
            slug='python-programming'
        )
        db.session.add(category)
        db.session.commit()

    plan = StudyPlan.query.filter_by(language='Python', name='Python Beginner Path').first()
    if not plan:
        plan = StudyPlan(
            name='Python Beginner Path',
            description='Step-by-step Python lessons with mini projects and a final project.',
            duration='4 weeks',
            difficulty='Beginner',
            language='Python'
        )
        db.session.add(plan)
        db.session.commit()

    def get_tag(name):
        slug = slugify(name)
        tag = Tag.query.filter_by(slug=slug).first()
        if not tag:
            tag = Tag(name=name, slug=slug)
            db.session.add(tag)
        return tag

    lesson_extras = {
        'python-lesson-1-setup-hello-world': {
            'takeaways': [
                'Install Python and run a script',
                'Use print() and input() confidently',
                'Store user input in variables'
            ],
            'steps': [
                'Create a file named greeting.py',
                'Ask for name and favorite color',
                'Print a formatted greeting'
            ]
        },
        'python-lesson-2-data-types-operators': {
            'takeaways': [
                'Know int, float, str, bool',
                'Use arithmetic and comparison operators',
                'Convert between types when needed'
            ],
            'steps': [
                'Read two numbers from input',
                'Ask for an operator',
                'Calculate and display the result'
            ]
        },
        'python-lesson-3-strings-formatting': {
            'takeaways': [
                'Slice and transform strings',
                'Use f-strings for clean output',
                'Count words and characters'
            ],
            'steps': [
                'Ask for a sentence',
                'Split into words and count',
                'Display results with f-strings'
            ]
        },
        'python-lesson-4-lists-tuples': {
            'takeaways': [
                'Create lists and tuples',
                'Add and remove items from a list',
                'Loop over collections'
            ],
            'steps': [
                'Create an empty list',
                'Ask for 5 items and append',
                'Print the list line by line'
            ]
        },
        'python-lesson-5-dictionaries-sets': {
            'takeaways': [
                'Store data as key-value pairs',
                'Access dictionary values by key',
                'Use sets to keep items unique'
            ],
            'steps': [
                'Ask for 3 names and numbers',
                'Save them in a dictionary',
                'Print each contact'
            ]
        },
        'python-lesson-6-conditionals': {
            'takeaways': [
                'Write if/elif/else blocks',
                'Combine conditions with and/or',
                'Control program flow'
            ],
            'steps': [
                'Ask for a numeric score',
                'Use if/elif to assign a grade',
                'Print the final grade'
            ]
        },
        'python-lesson-7-loops': {
            'takeaways': [
                'Loop with for and while',
                'Use break and continue',
                'Repeat actions until a condition is met'
            ],
            'steps': [
                'Pick a secret number',
                'Loop until the user guesses',
                'Count attempts and print the total'
            ]
        },
        'python-lesson-8-functions': {
            'takeaways': [
                'Define and call functions',
                'Return values from functions',
                'Pass arguments into functions'
            ],
            'steps': [
                'Create a BMI function',
                'Get height and weight from input',
                'Print a category based on the result'
            ]
        },
        'python-lesson-9-modules-venv': {
            'takeaways': [
                'Import built-in modules',
                'Organize code into files',
                'Understand virtual environments'
            ],
            'steps': [
                'Use random.randint()',
                'Roll two dice',
                'Loop until the user stops'
            ]
        },
        'python-lesson-10-file-handling': {
            'takeaways': [
                'Read and write files safely',
                'Use with open()',
                'Append data to a file'
            ],
            'steps': [
                'Ask for a journal entry',
                'Append it to a file',
                'Print a confirmation message'
            ]
        },
        'python-lesson-11-exceptions': {
            'takeaways': [
                'Handle invalid input',
                'Prevent crashes with try/except',
                'Use finally for cleanup'
            ],
            'steps': [
                'Ask for two numbers',
                'Divide safely with try/except',
                'Handle divide-by-zero errors'
            ]
        },
        'python-lesson-12-oop-basics': {
            'takeaways': [
                'Create classes and objects',
                'Use __init__ and methods',
                'Store state on objects'
            ],
            'steps': [
                'Create a BankAccount class',
                'Add deposit and withdraw methods',
                'Test with sample operations'
            ]
        },
        'python-final-project-cli-task-manager': {
            'takeaways': [
                'Build a complete CLI app',
                'Use functions and data structures together',
                'Persist data to a file'
            ],
            'steps': [
                'Design your task list structure',
                'Implement add/list/complete/delete',
                'Save tasks to a JSON file'
            ]
        },
        'python-lesson-13-list-comprehensions': {
            'takeaways': [
                'Write shorter loops with comprehensions',
                'Filter items in one line',
                'Keep code readable'
            ],
            'steps': [
                'Create a list of numbers 1-20',
                'Use a comprehension to keep even numbers',
                'Print the resulting list'
            ]
        },
        'python-lesson-14-scope-and-variables': {
            'takeaways': [
                'Understand local vs global scope',
                'Avoid variable name clashes',
                'Use return values instead of globals'
            ],
            'steps': [
                'Create a function that uses a local variable',
                'Create a global variable and read it safely',
                'Explain the difference in output'
            ]
        },
        'python-lesson-15-json-data': {
            'takeaways': [
                'Store data as JSON',
                'Read/write JSON files',
                'Convert dicts to JSON strings'
            ],
            'steps': [
                'Create a dict with name and age',
                'Save it to a JSON file',
                'Load it and print the result'
            ]
        },
        'python-lesson-16-basic-algorithms': {
            'takeaways': [
                'Think step-by-step about problems',
                'Write clean loops and conditions',
                'Test with different inputs'
            ],
            'steps': [
                'Write a function to find the max in a list',
                'Test it with 3 different lists',
                'Print results clearly'
            ]
        },
        'python-lesson-17-debugging-and-testing': {
            'takeaways': [
                'Use print() for debugging',
                'Read error messages carefully',
                'Write simple tests with assert'
            ],
            'steps': [
                'Write a small function',
                'Add 3 assert tests',
                'Fix any failing test'
            ]
        },
        'python-lesson-18-working-with-apis': {
            'takeaways': [
                'Call a public API with urllib',
                'Parse JSON responses',
                'Handle network errors'
            ],
            'steps': [
                'Fetch a public JSON endpoint',
                'Extract one field from the response',
                'Print a friendly summary'
            ]
        },
        'python-lesson-19-file-paths-directories': {
            'takeaways': [
                'Use pathlib for file paths',
                'Create folders safely',
                'List files in a directory'
            ],
            'steps': [
                'Create a folder named data',
                'Create a file inside it',
                'List files and print their names'
            ]
        },
        'python-lesson-20-recursion-basics': {
            'takeaways': [
                'Understand base and recursive cases',
                'Trace recursive calls',
                'Use recursion for simple problems'
            ],
            'steps': [
                'Write a recursive factorial function',
                'Test it with 5 and 7',
                'Add a base case message'
            ]
        },
        'python-lesson-21-basic-data-structures': {
            'takeaways': [
                'Model stacks and queues with lists/deques',
                'Know when to use each structure',
                'Keep operations efficient'
            ],
            'steps': [
                'Build a stack with push/pop',
                'Build a queue with append/popleft',
                'Print each operation result'
            ]
        }
    }

    lessons = PYTHON_LESSONS


    created_count = 0
    base_time = datetime.utcnow() - timedelta(days=1)
    for index, lesson in enumerate(lessons):
        exists = Tutorial.query.filter_by(slug=lesson['slug']).first()
        extras = lesson_extras.get(lesson['slug'])
        extra_content = ""
        lesson_time = base_time + timedelta(minutes=index * 10)
        if extras:
            extra_content = "\n\n## Key Takeaways\n" + "\n".join([f"- {item}" for item in extras['takeaways']])
            extra_content += "\n\n## Mini Project Steps\n" + "\n".join([f"- {step}" for step in extras['steps']])

        if exists:
            content = lesson['content']
            if "## Practice Lab" in content:
                content = re.sub(r"\n## Practice Lab[\\s\\S]*$", "", content).strip()
            if extras and "## Key Takeaways" not in content:
                content = content + extra_content
            updates = False
            if exists.title != lesson['title']:
                exists.title = lesson['title']
                updates = True
            if exists.description != lesson['description']:
                exists.description = lesson['description']
                updates = True
            if content != (exists.content or ""):
                exists.content = content
                updates = True
            if exists.created_at != lesson_time:
                exists.created_at = lesson_time
                updates = True
            if updates:
                db.session.commit()
            continue
        tutorial = Tutorial(
            title=lesson['title'],
            slug=lesson['slug'],
            description=lesson['description'],
            content=lesson['content'] + extra_content,
            author='OSAR Tech',
            difficulty='Beginner',
            duration='30-45 min',
            is_published=True,
            category_id=category.id,
            study_plan_id=plan.id,
            created_at=lesson_time
        )
        for tag_name in lesson['tags']:
            tutorial.tags.append(get_tag(tag_name))
        db.session.add(tutorial)
        db.session.flush()
        for quiz in lesson.get('quiz', []):
            question = QuizQuestion(
                tutorial_id=tutorial.id,
                question=quiz['question'],
                options_json=json.dumps(quiz['options']),
                correct_index=quiz['correct_index']
            )
            db.session.add(question)
        created_count += 1

    db.session.commit()
    return created_count

def create_html_beginner_curriculum():
    """Create a beginner HTML curriculum."""
    category = Category.query.filter_by(slug='html-basics').first()
    if not category:
        category = Category(
            name='HTML Basics',
            description='Learn HTML from scratch for building web pages',
            icon='HTML',
            slug='html-basics'
        )
        db.session.add(category)
        db.session.commit()

    plan = StudyPlan.query.filter_by(language='HTML', name='HTML Beginner Path').first()
    if not plan:
        plan = StudyPlan(
            name='HTML Beginner Path',
            description='Step-by-step HTML lessons with practical examples.',
            duration='3 weeks',
            difficulty='Beginner',
            language='HTML'
        )
        db.session.add(plan)
        db.session.commit()

    def get_tag(name):
        slug = slugify(name)
        tag = Tag.query.filter_by(slug=slug).first()
        if not tag:
            tag = Tag(name=name, slug=slug)
            db.session.add(tag)
        return tag

    lessons = HTML_LESSONS
    created_count = 0
    base_time = datetime.utcnow() - timedelta(days=1)
    for index, lesson in enumerate(lessons):
        exists = Tutorial.query.filter_by(slug=lesson['slug']).first()
        lesson_time = base_time + timedelta(minutes=index * 8)
        if exists:
            if exists.content != (lesson['content'] or ''):
                exists.content = lesson['content']
            if exists.created_at != lesson_time:
                exists.created_at = lesson_time
            db.session.commit()
            continue

        tutorial = Tutorial(
            title=lesson['title'],
            slug=lesson['slug'],
            description=lesson['description'],
            content=lesson['content'],
            author='OSAR Tech',
            difficulty='Beginner',
            duration='20-30 min',
            is_published=True,
            category_id=category.id,
            study_plan_id=plan.id,
            created_at=lesson_time
        )
        for tag_name in lesson['tags']:
            tutorial.tags.append(get_tag(tag_name))
        db.session.add(tutorial)
        db.session.flush()
        for quiz in lesson.get('quiz', []):
            question = QuizQuestion(
                tutorial_id=tutorial.id,
                question=quiz['question'],
                options_json=json.dumps(quiz['options']),
                correct_index=quiz['correct_index']
            )
            db.session.add(question)
        created_count += 1

    db.session.commit()
    return created_count

# Search tutorials (full-text with filters)
@app.route('/search')
def search_tutorials():
    query_text = request.args.get('q', '').strip()
    tag = request.args.get('tag')
    difficulty = request.args.get('difficulty')
    category = request.args.get('category')
    language = request.args.get('language')
    include_unpublished = parse_bool(request.args.get('include_unpublished'), False)

    tutorials_query = Tutorial.query
    if not include_unpublished or not (current_user.is_authenticated and is_super_admin(current_user)):
        tutorials_query = tutorials_query.filter_by(is_published=True)

    if query_text:
        like = f'%{query_text}%'
        tutorials_query = tutorials_query.filter(
            or_(
                Tutorial.title.ilike(like),
                Tutorial.description.ilike(like),
                Tutorial.content.ilike(like)
            )
        )

    if difficulty:
        tutorials_query = tutorials_query.filter(Tutorial.difficulty.ilike(difficulty))

    if category:
        if str(category).isdigit():
            tutorials_query = tutorials_query.filter_by(category_id=int(category))
        else:
            tutorials_query = tutorials_query.join(Category).filter(
                or_(
                    Category.slug == category,
                    Category.name.ilike(category)
                )
            )

    if language:
        tutorials_query = tutorials_query.join(StudyPlan, isouter=True).filter(StudyPlan.language.ilike(language))

    if tag:
        tutorials_query = tutorials_query.join(Tutorial.tags).filter(
            or_(
                Tag.slug == tag,
                Tag.name.ilike(tag)
            )
        )

    results = tutorials_query.order_by(Tutorial.created_at.desc()).all()
    return jsonify({'count': len(results), 'results': [tut.to_dict() for tut in results]})

# Notifications
@app.route('/notifications', methods=['GET'])
@login_required
def list_notifications():
    notes = Notification.query.filter_by(user_id=current_user.id).order_by(Notification.created_at.desc()).all()
    return jsonify({'notifications': [note.to_dict() for note in notes]})

@app.route('/notifications/read/<int:notification_id>', methods=['POST'])
@login_required
def mark_notification_read(notification_id):
    note = Notification.query.filter_by(id=notification_id, user_id=current_user.id).first()
    if not note:
        return jsonify({'error': 'notification not found'}), 404
    note.is_read = True
    db.session.commit()
    return jsonify({'notification': note.to_dict()})

@app.route('/notifications/read-all', methods=['POST'])
@login_required
def mark_all_notifications_read():
    Notification.query.filter_by(user_id=current_user.id, is_read=False).update({'is_read': True})
    db.session.commit()
    return jsonify({'message': 'all notifications marked as read'})

@app.route('/notifications/reminder', methods=['POST'])
@login_required
def send_plan_reminder():
    data = get_payload()
    enrollment_id = data.get('enrollment_id')
    enrollment = None
    if enrollment_id:
        enrollment = Enrollment.query.filter_by(id=enrollment_id, user_id=current_user.id).first()
    if not enrollment:
        enrollment = Enrollment.query.filter_by(user_id=current_user.id, status='active').first()
    if not enrollment:
        return jsonify({'error': 'no active enrollment found'}), 404

    message = data.get('message') or f'Reminder: continue your {enrollment.study_plan.name} plan.'
    create_notification(
        user_id=current_user.id,
        message=message,
        link='/dashboard'
    )
    db.session.commit()
    return jsonify({'message': 'reminder created'})

# Auth routes
@app.route('/forgot-password', methods=['GET', 'POST'])
@limiter.limit("5 per hour")
def forgot_password():
    if current_user.is_authenticated:
        return redirect(url_for('index'))

    if request.method == 'POST':
        email = (request.form.get('email') or '').strip().lower()
        user = User.query.filter(func.lower(User.email) == email).first() if email else None
        if user:
            # Keep user enumeration protection in UI; only log in development.
            if not is_production:
                token = generate_password_reset_token(user)
                reset_link = url_for('reset_password', token=token, _external=True)
                print(f'[DEV] Password reset link for {email}: {reset_link}')
        flash('If that email exists, a reset link is ready.', 'info')
    return render_template('forgot_password.html')

@app.route('/reset-password/<token>', methods=['GET', 'POST'])
@limiter.limit("10 per hour")
def reset_password(token):
    if current_user.is_authenticated:
        return redirect(url_for('index'))

    user = verify_password_reset_token(token)
    if not user:
        flash('Reset link is invalid or expired. Request a new one.', 'error')
        return redirect(url_for('forgot_password'))

    if request.method == 'POST':
        password = request.form.get('password') or ''
        confirm_password = request.form.get('confirm_password') or ''
        if len(password) < 8:
            flash('Password must be at least 8 characters.', 'error')
            return render_template('reset_password.html', token=token)
        if password != confirm_password:
            flash('Passwords do not match.', 'error')
            return render_template('reset_password.html', token=token)
        user.set_password(password)
        db.session.commit()
        flash('Password updated. You can login now.', 'success')
        return redirect(url_for('login'))

    return render_template('reset_password.html', token=token)

@app.route('/login', methods=['GET', 'POST'])
@limiter.limit("5 per minute")
def login():
    if current_user.is_authenticated:
        return redirect(url_for('index'))
    
    if request.method == 'POST':
        username = (request.form.get('username') or '').strip()
        password = request.form.get('password') or ''
        if not username or not password:
            flash('Username/email and password are required.', 'error')
            return render_template('login.html')
        
        user = User.query.filter(
            or_(User.username == username, User.email == username)
        ).first()
        
        if user and user.check_password(password):
            login_user(user)
            flash('Welcome back!', 'success')
            next_page = request.args.get('next')
            return redirect(next_page or url_for('index'))
        else:
            flash('Invalid username or password', 'error')
    
    return render_template('login.html')

@app.route('/register', methods=['GET', 'POST'])
@limiter.limit("3 per minute")
def register():
    if current_user.is_authenticated:
        return redirect(url_for('index'))
    
    if request.method == 'POST':
        username = (request.form.get('username') or '').strip()
        email = (request.form.get('email') or '').strip().lower()
        password = request.form.get('password') or ''
        if not username or not email or not password:
            flash('Username, email, and password are required.', 'error')
            return redirect(url_for('register'))
        if len(password) < 8:
            flash('Password must be at least 8 characters.', 'error')
            return redirect(url_for('register'))
        if not re.match(r'^[A-Za-z0-9_.-]{3,80}$', username):
            flash('Username must be 3-80 characters and use letters, numbers, ., _, or -.', 'error')
            return redirect(url_for('register'))
        
        # Check if user exists
        if User.query.filter_by(username=username).first():
            flash('Username already exists', 'error')
            return redirect(url_for('register'))
        
        if User.query.filter(func.lower(User.email) == email).first():
            flash('Email already registered', 'error')
            return redirect(url_for('register'))
        
        # Create new user
        user = User(username=username, email=email)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        
        flash('Registration successful! Please login.', 'success')
        return redirect(url_for('login'))
    
    return render_template('register.html')

@app.route('/logout')
@login_required
def logout():
    logout_user()
    flash('You have been logged out', 'info')
    return redirect(url_for('landing'))

@app.route('/init-db')
@admin_required
def init_db():
    """Initialize database with sample data"""
    with app.app_context():
        python_created = create_python_beginner_curriculum()
        html_created = create_html_beginner_curriculum()
        return jsonify({
            'message': 'Curriculum sync complete.',
            'python_created': python_created,
            'html_created': html_created
        })

# API Routes (JSON)
@app.route('/api/categories')
def api_categories():
    categories = Category.query.all()
    return jsonify({'categories': [cat.to_dict() for cat in categories]})

@app.route('/api/tutorials')
def api_tutorials():
    tutorials = Tutorial.query.all()
    return jsonify({'tutorials': [tut.to_dict() for tut in tutorials]})

if __name__ == '__main__':
    print("Starting OSAR Tech...")
    print("Open http://127.0.0.1:5000 in your browser")
    app.run(debug=app.config['DEBUG'])
