from django.apps import AppConfig
from django.db.backends.signals import connection_created


def _configure_sqlite_connection(sender, connection, **kwargs):
    """Apply safe in-memory session PRAGMAs for SQLite without enabling WAL on NFS."""
    if connection.vendor == 'sqlite':
        with connection.cursor() as cursor:
            cursor.execute('PRAGMA temp_store = MEMORY;')
            cursor.execute('PRAGMA cache_size = -16000;')


class App3DmageManagementConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'app_3dmage_management'

    def ready(self):
        connection_created.connect(
            _configure_sqlite_connection,
            dispatch_uid='sqlite_safe_pragmas',
        )
