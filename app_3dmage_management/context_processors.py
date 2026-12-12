from django.core.cache import cache
from .models import Notification, Note

NAVBAR_BADGE_CACHE_TTL = 60


def navbar_badges(request):
    """Provide cached unread notifications and active notes counts for authenticated base template renders."""
    user = getattr(request, 'user', None)
    if not user or not user.is_authenticated or request.headers.get('HX-Request'):
        return {}

    unread_count = cache.get('navbar_unread_notifications_count')
    if unread_count is None:
        unread_count = Notification.objects.filter(
            is_read=False,
            is_dismissed=False,
            is_resolved=False,
        ).count()
        cache.set('navbar_unread_notifications_count', unread_count, NAVBAR_BADGE_CACHE_TTL)

    active_notes_count = cache.get('navbar_active_notes_count')
    if active_notes_count is None:
        active_notes_count = Note.objects.filter(is_completed=False).count()
        cache.set('navbar_active_notes_count', active_notes_count, NAVBAR_BADGE_CACHE_TTL)

    return {
        'navbar_unread_notifications_count': unread_count,
        'navbar_active_notes_count': active_notes_count,
    }
