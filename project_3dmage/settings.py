from pathlib import Path
import os
import sys
import dj_database_url
import dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

# Carica il file .env solo se esiste
dotenv.load_dotenv(BASE_DIR / '.env', override=True)

IS_TESTING = 'test' in sys.argv or 'test_coverage' in sys.argv

# --- Ambiente: Produzione o Sviluppo ---
IS_PRODUCTION = 'PYTHONANYWHERE_DOMAIN' in os.environ

if IS_PRODUCTION:
    # --- Produzione su PythonAnywhere ---
    SECRET_KEY = os.environ.get('SECRET_KEY', 'unsafe-default-key')
    DEBUG = False
    raw_domain = os.environ.get('PYTHONANYWHERE_DOMAIN', '').strip()
    if raw_domain.endswith('.pythonanywhere.com'):
        domain_full = raw_domain
        domain_short = raw_domain.replace('.pythonanywhere.com', '')
    else:
        domain_full = f"{raw_domain}.pythonanywhere.com" if raw_domain else 'localhost'
        domain_short = raw_domain or 'localhost'

    ALLOWED_HOSTS = [h for h in set([domain_short, domain_full, f"www.{domain_full}"]) if h]
    CSRF_TRUSTED_ORIGINS = [
        f"https://{domain_full}",
        f"https://{domain_short}",
    ]
    if raw_domain:
        CSRF_TRUSTED_ORIGINS.append(f"https://{raw_domain}")

    # Reverse proxy header for PythonAnywhere (Nginx -> WSGI)
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_BROWSER_XSS_FILTER = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
else:
    # --- Locale ---
    SECRET_KEY = os.getenv('SECRET_KEY', 'dev-insecure-key')
    DEBUG = True
    ALLOWED_HOSTS = ['*']
    CSRF_TRUSTED_ORIGINS = ['http://127.0.0.1:8000', 'http://localhost:8000']

# --- Sicurezza CSRF e Sessioni ---
CSRF_COOKIE_SAMESITE = 'Lax'
SESSION_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_HTTPONLY = False  # Necessario per JS se legge il cookie direttamente
SESSION_COOKIE_HTTPONLY = True

# --- App e Middleware ---
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'app_3dmage_management',
]

if not IS_PRODUCTION:
    INSTALLED_APPS.append('debug_toolbar')

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

if not IS_PRODUCTION:
    MIDDLEWARE.append('debug_toolbar.middleware.DebugToolbarMiddleware')

ROOT_URLCONF = 'project_3dmage.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'app_3dmage_management.context_processors.navbar_badges',
            ],
        },
    },
]

WSGI_APPLICATION = 'project_3dmage.wsgi.application'

# --- Cache (in-RAM per worker singolo su PythonAnywhere Free) ---
CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
        'LOCATION': '3dmage-default-cache',
        'TIMEOUT': 300,
        'OPTIONS': {'MAX_ENTRIES': 1000},
    }
}
SMART_ALERTS_COOLDOWN_SECONDS = 0 if IS_TESTING else 600

# --- Database ---
MYSQL_NAME = os.environ.get('MYSQL_NAME', '').strip()
MYSQL_USER = os.environ.get('MYSQL_USER', '').strip()
MYSQL_PASSWORD = os.environ.get('MYSQL_PASSWORD', '')
MYSQL_HOST = os.environ.get('MYSQL_HOST', '').strip()
MYSQL_PORT = os.environ.get('MYSQL_PORT', '3306').strip() or '3306'

if MYSQL_NAME and MYSQL_USER and MYSQL_HOST:
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.mysql',
            'NAME': MYSQL_NAME,
            'USER': MYSQL_USER,
            'PASSWORD': MYSQL_PASSWORD,
            'HOST': MYSQL_HOST,
            'PORT': MYSQL_PORT,
            'CONN_MAX_AGE': 240,
            'CONN_HEALTH_CHECKS': True,
            'OPTIONS': {
                'init_command': "SET sql_mode='STRICT_TRANS_TABLES'",
                'charset': 'utf8mb4',
            },
        }
    }
else:
    DATABASES = {
        'default': dj_database_url.config(
            default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}",
            conn_max_age=240,
            conn_health_checks=True,
        )
    }

# Override database configuration per engine
if DATABASES['default']['ENGINE'] == 'django.db.backends.mysql':
    DATABASES['default']['CONN_MAX_AGE'] = 240
    DATABASES['default']['CONN_HEALTH_CHECKS'] = True
    DATABASES['default'].setdefault('OPTIONS', {})
    DATABASES['default']['OPTIONS'].setdefault('init_command', "SET sql_mode='STRICT_TRANS_TABLES'")
    DATABASES['default']['OPTIONS'].setdefault('charset', 'utf8mb4')
elif DATABASES['default']['ENGINE'] == 'django.db.backends.sqlite3':
    DATABASES['default'].setdefault('OPTIONS', {})
    DATABASES['default']['OPTIONS']['timeout'] = 20  # Aumentato per ridurre i lock (niente WAL su NFS)


# --- Password Validation ---
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

# --- Static files ---
STATIC_URL = '/static/'
STATICFILES_DIRS = []
STATIC_ROOT = BASE_DIR / 'staticfiles'
STORAGES = {
    'default': {
        'BACKEND': 'django.core.files.storage.FileSystemStorage',
    },
    'staticfiles': {
        'BACKEND': (
            'django.contrib.staticfiles.storage.StaticFilesStorage'
            if IS_TESTING
            else 'whitenoise.storage.CompressedManifestStaticFilesStorage'
        ),
    },
}
WHITENOISE_MANIFEST_STRICT = False


# --- Locale ---
# --- Locale ---
LANGUAGE_CODE = 'it'
TIME_ZONE = 'Europe/Rome'
USE_I18N = True
USE_L10N = False  # Disabilitato per forzare i formati qui sotto
USE_TZ = True

# Formati Data
DATE_FORMAT = 'd/m/Y' 
DATETIME_FORMAT = 'd/m/Y H:i'
SHORT_DATE_FORMAT = 'd/m/Y'
SHORT_DATETIME_FORMAT = 'd/m/Y H:i'
DATE_INPUT_FORMATS = ['%d/%m/%Y', '%Y-%m-%d']
DATETIME_INPUT_FORMATS = ['%d/%m/%Y %H:%M', '%Y-%m-%d %H:%M']

# --- Chiavi primarie e autenticazione ---
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

INTERNAL_IPS = ['127.0.0.1'] if not IS_PRODUCTION else []

LOGIN_URL = 'login'
LOGIN_REDIRECT_URL = 'project_dashboard'
# --- Media files (Uploads) ---
MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'
