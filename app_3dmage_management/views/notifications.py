import sys
from datetime import timedelta
from decimal import Decimal
from django.conf import settings
from django.core.cache import cache
from django.db.models import Q
from django.shortcuts import get_object_or_404, render, redirect
from django.http import JsonResponse
from django.views.decorators.http import require_POST
from django.contrib.auth.decorators import login_required
from django.utils import timezone

from ..models import Notification, Note, Spool, RawMaterial, WorkOrder, get_global_setting
from ..utils import invalidate_navbar_badges_cache


def get_notification_settings():
    """Return notification preferences stored in GlobalSetting."""
    return {
        'enable_notes': bool(get_global_setting('notif_enable_notes', Decimal('1'))),
        'enable_orders': bool(get_global_setting('notif_enable_orders', Decimal('1'))),
        'enable_spools': bool(get_global_setting('notif_enable_spools', Decimal('1'))),
        'spool_threshold_g': max(0, int(get_global_setting('notif_spool_threshold_g', Decimal('150')))),
        'enable_raw_materials': bool(get_global_setting('notif_enable_raw_materials', Decimal('1'))),
        'raw_materials_active_only': bool(get_global_setting('notif_raw_materials_active_only', Decimal('0'))),
    }


def _truncate_msg(msg, max_len=255):
    if len(msg) <= max_len:
        return msg
    return msg[:max_len - 3] + '...'


def _severity_rank(level):
    if level == Notification.NotificationLevel.DANGER:
        return 2
    if level == Notification.NotificationLevel.WARNING:
        return 1
    return 0


def _upsert_alert(
    existing_by_key,
    to_create,
    to_update,
    alert_key,
    category,
    message,
    level,
    related_url,
    now,
    meta=None,
    reopen_check=None,
):
    """Create, reactivate, reopen, or silently update a keyed smart notification."""
    msg = _truncate_msg(message)
    meta_val = meta or {}
    existing = existing_by_key.get(alert_key)

    if existing is None:
        to_create.append(
            Notification(
                alert_key=alert_key,
                category=category,
                message=msg,
                level=level,
                related_url=related_url,
                meta=meta_val,
                created_at=now,
                is_read=False,
                is_dismissed=False,
                is_resolved=False,
            )
        )
        return

    if existing.is_resolved:
        existing.category = category
        existing.message = msg
        existing.level = level
        existing.related_url = related_url
        existing.meta = meta_val
        existing.is_resolved = False
        existing.resolved_at = None
        existing.is_read = False
        existing.is_dismissed = False
        existing.created_at = now
        to_update.append(existing)
        return

    should_reopen = (
        reopen_check(existing)
        if reopen_check is not None
        else _severity_rank(level) > _severity_rank(existing.level)
    )

    if should_reopen:
        existing.category = category
        existing.message = msg
        existing.level = level
        existing.related_url = related_url
        existing.meta = meta_val
        existing.is_read = False
        existing.is_dismissed = False
        existing.created_at = now
        to_update.append(existing)
    elif (
        existing.category != category
        or existing.message != msg
        or existing.level != level
        or existing.related_url != related_url
        or (existing.meta or {}) != meta_val
    ):
        existing.category = category
        existing.message = msg
        existing.level = level
        existing.related_url = related_url
        existing.meta = meta_val
        to_update.append(existing)


def generate_smart_alerts(force=False):
    """
    Sincronizza gli alert automatici stateful in base allo stato corrente del sistema:
    - Note/promemoria scaduti o in scadenza oggi
    - Ordini di lavoro in ritardo rispetto alla data di consegna
    - Riepilogo bobine filamento sotto soglia o esaurite
    - Riepilogo materie prime con stock a zero o negativo
    Le notifiche lette o ignorate non vengono rigenerate (si riaprono solo per peggioramento
    o nuovi elementi nel riepilogo, oppure se il problema viene risolto e si ripresenta).
    """
    default_cooldown = 0 if ('test' in sys.argv or 'test_coverage' in sys.argv) else 600
    cooldown = getattr(settings, 'SMART_ALERTS_COOLDOWN_SECONDS', default_cooldown)
    if not force and cooldown > 0 and cache.get('smart_alerts_last_run'):
        return

    now = timezone.now()
    today = now.date()
    cfg = get_notification_settings()

    existing_by_key = {
        n.alert_key: n
        for n in Notification.objects.filter(alert_key__isnull=False)
    }

    active_alert_keys = set()
    to_create = []
    to_update = []

    # 1. Note scadute o in scadenza oggi
    if cfg['enable_notes']:
        active_due_notes = Note.objects.filter(
            is_completed=False,
            due_date__lte=today
        ).order_by('due_date')[:20]

        for note in active_due_notes:
            alert_key = f"note:{note.id}"
            if note.due_date < today:
                msg = f"Promemoria scaduto: {note.title}"
                lvl = Notification.NotificationLevel.DANGER
            else:
                msg = f"Promemoria per oggi: {note.title}"
                lvl = Notification.NotificationLevel.WARNING

            active_alert_keys.add(alert_key)
            _upsert_alert(
                existing_by_key=existing_by_key,
                to_create=to_create,
                to_update=to_update,
                alert_key=alert_key,
                category=Notification.NotificationCategory.NOTE,
                message=msg,
                level=lvl,
                related_url='/notes/',
                now=now,
            )

    # 2. Ordini di lavoro in ritardo
    if cfg['enable_orders']:
        overdue_orders = WorkOrder.objects.filter(
            status__in=[WorkOrder.Status.TODO, WorkOrder.Status.PRINTING],
            delivery_date__isnull=False,
            delivery_date__lt=today
        ).order_by('delivery_date')[:20]

        for order in overdue_orders:
            alert_key = f"order:{order.id}"
            name_info = f" ({order.name})" if order.name else ""
            msg = f"Ordine #{order.id}{name_info} in ritardo sulla consegna!"
            active_alert_keys.add(alert_key)
            _upsert_alert(
                existing_by_key=existing_by_key,
                to_create=to_create,
                to_update=to_update,
                alert_key=alert_key,
                category=Notification.NotificationCategory.ORDER,
                message=msg,
                level=Notification.NotificationLevel.DANGER,
                related_url=f"/project/{order.id}/",
                now=now,
            )

    # 3. Riepilogo bobine sotto soglia o esaurite
    if cfg['enable_spools']:
        threshold_g = cfg['spool_threshold_g']
        low_spools = list(
            Spool.objects.filter(is_active=True)
            .select_related('filament')
            .with_weights()
            .filter(annotated_remaining_weight__lte=threshold_g)
            .order_by('annotated_remaining_weight', 'id')
        )
        if low_spools:
            empty_spools = [
                s for s in low_spools
                if float(s.annotated_remaining_weight or 0) <= 0
            ]
            low_ids = sorted(s.id for s in low_spools)
            empty_ids = sorted(s.id for s in empty_spools)
            new_meta = {'low_ids': low_ids, 'empty_ids': empty_ids}
            lvl = (
                Notification.NotificationLevel.DANGER
                if empty_spools
                else Notification.NotificationLevel.WARNING
            )

            if len(low_spools) == 1:
                s = low_spools[0]
                rem_g = round(float(s.annotated_remaining_weight or 0), 1)
                if rem_g <= 0:
                    msg = f"1 bobina esaurita (0g): Bobina #{s.id} ({s.filament})"
                else:
                    msg = f"1 bobina sotto soglia ({threshold_g}g): Bobina #{s.id} ({s.filament}, {rem_g}g)"
            else:
                preview = ', '.join(f"Bobina #{s.id} ({s.filament})" for s in low_spools[:3])
                extra = f" (+{len(low_spools) - 3})" if len(low_spools) > 3 else ""
                if len(empty_spools) == len(low_spools):
                    msg = f"{len(low_spools)} bobine esaurite (0g): {preview}{extra}"
                elif empty_spools:
                    msg = f"{len(low_spools)} bobine sotto soglia ({len(empty_spools)} esaurite): {preview}{extra}"
                else:
                    msg = f"{len(low_spools)} bobine sotto soglia ({threshold_g}g): {preview}{extra}"

            def _spools_reopen_check(existing):
                old_meta = existing.meta or {}
                has_new_low = bool(set(low_ids) - set(old_meta.get('low_ids', [])))
                has_new_empty = bool(set(empty_ids) - set(old_meta.get('empty_ids', [])))
                return has_new_low or has_new_empty

            active_alert_keys.add('summary:spools_low')
            _upsert_alert(
                existing_by_key=existing_by_key,
                to_create=to_create,
                to_update=to_update,
                alert_key='summary:spools_low',
                category=Notification.NotificationCategory.SPOOL,
                message=msg,
                level=lvl,
                related_url='/filaments/',
                now=now,
                meta=new_meta,
                reopen_check=_spools_reopen_check,
            )

    # 4. Riepilogo materie prime a stock esaurito o negativo
    if cfg['enable_raw_materials']:
        raw_qs = RawMaterial.objects.with_stock_info().filter(annotated_available_quantity__lte=0)
        if cfg['raw_materials_active_only']:
            raw_qs = raw_qs.filter(annotated_total_pending__gt=0)
        low_materials = list(raw_qs.order_by('annotated_available_quantity', 'name'))

        if low_materials:
            low_ids = sorted(m.id for m in low_materials)
            neg_ids = sorted(m.id for m in low_materials if (m.annotated_available_quantity or 0) < 0)
            new_meta = {'ids': low_ids, 'neg_ids': neg_ids}
            lvl = (
                Notification.NotificationLevel.DANGER
                if neg_ids
                else Notification.NotificationLevel.WARNING
            )

            if len(low_materials) == 1:
                m = low_materials[0]
                stock = m.annotated_available_quantity or 0
                msg = f"1 materia prima esaurita: {m.name} (scorta: {stock})"
            else:
                preview = ', '.join(m.name for m in low_materials[:3])
                extra = f" (+{len(low_materials) - 3})" if len(low_materials) > 3 else ""
                msg = f"{len(low_materials)} materie prime esaurite: {preview}{extra}"

            def _raw_materials_reopen_check(existing):
                old_meta = existing.meta or {}
                has_new_low = bool(set(low_ids) - set(old_meta.get('ids', [])))
                has_new_neg = bool(set(neg_ids) - set(old_meta.get('neg_ids', [])))
                return has_new_low or has_new_neg

            active_alert_keys.add('summary:raw_materials_low')
            _upsert_alert(
                existing_by_key=existing_by_key,
                to_create=to_create,
                to_update=to_update,
                alert_key='summary:raw_materials_low',
                category=Notification.NotificationCategory.RAW_MATERIAL,
                message=msg,
                level=lvl,
                related_url='/inventory/raw-materials/',
                now=now,
                meta=new_meta,
                reopen_check=_raw_materials_reopen_check,
            )

    # 5. Auto-risoluzione delle notifiche il cui problema è rientrato
    for key, existing in existing_by_key.items():
        if not existing.is_resolved and key not in active_alert_keys:
            existing.is_resolved = True
            existing.resolved_at = now
            existing.is_read = True
            existing.meta = {}
            to_update.append(existing)

    if to_create:
        Notification.objects.bulk_create(to_create)
    if to_update:
        Notification.objects.bulk_update(
            to_update,
            [
                'category', 'message', 'level', 'related_url',
                'is_read', 'is_dismissed', 'is_resolved', 'resolved_at',
                'meta', 'created_at',
            ],
        )

    # 6. Pulizia automatica dopo 30 giorni solo per notifiche risolte o manuali già lette
    cutoff = now - timedelta(days=30)
    deleted_count, _ = Notification.objects.filter(created_at__lt=cutoff).filter(
        Q(is_resolved=True) | Q(alert_key__isnull=True, is_read=True)
    ).delete()

    if to_create or to_update or deleted_count:
        invalidate_navbar_badges_cache()

    if cooldown > 0:
        cache.set('smart_alerts_last_run', True, cooldown)


@login_required
def api_get_notifications(request):
    generate_smart_alerts()

    notifications = Notification.objects.filter(
        is_read=False,
        is_dismissed=False,
        is_resolved=False,
    ).order_by('-created_at')
    count = notifications.count()
    items = list(notifications.values('id', 'message', 'level', 'category', 'related_url', 'created_at')[:8])

    for item in items:
        if item.get('created_at'):
            item['time_ago'] = timezone.localtime(item['created_at']).strftime('%d/%m %H:%M')

    return JsonResponse({
        'count': count,
        'notifications': items
    })


@require_POST
@login_required
def api_mark_notifications_as_read(request):
    Notification.objects.filter(is_read=False, is_dismissed=False).update(is_read=True)
    invalidate_navbar_badges_cache()
    return JsonResponse({'status': 'ok'})


@require_POST
@login_required
def api_mark_notification_read(request, notification_id):
    notification = get_object_or_404(Notification, id=notification_id)
    if not notification.is_read:
        notification.is_read = True
        notification.save(update_fields=['is_read'])
        invalidate_navbar_badges_cache()
    return JsonResponse({'status': 'ok'})


@require_POST
@login_required
def api_delete_notification(request, notification_id):
    notification = get_object_or_404(Notification, id=notification_id)
    if notification.alert_key and not notification.is_resolved:
        notification.is_dismissed = True
        notification.is_read = True
        notification.save(update_fields=['is_dismissed', 'is_read'])
    else:
        notification.delete()
    invalidate_navbar_badges_cache()
    return JsonResponse({'status': 'ok'})


@login_required
def notifications_dashboard(request):
    generate_smart_alerts()

    status_filter = request.GET.get('status', 'unread')  # unread, read, all
    category_filter = request.GET.get('category', '')

    base_qs = Notification.objects.filter(is_dismissed=False).order_by('-created_at')
    notifications_qs = base_qs

    if status_filter == 'unread':
        notifications_qs = notifications_qs.filter(is_read=False, is_resolved=False)
    elif status_filter == 'read':
        notifications_qs = notifications_qs.filter(Q(is_read=True) | Q(is_resolved=True))

    if category_filter in Notification.NotificationCategory.values:
        notifications_qs = notifications_qs.filter(category=category_filter)
    else:
        category_filter = ''

    unread_count = base_qs.filter(is_read=False, is_resolved=False).count()
    total_count = base_qs.count()

    context = {
        'notifications': notifications_qs[:100],
        'status_filter': status_filter,
        'category_filter': category_filter,
        'categories': Notification.NotificationCategory.choices,
        'unread_count': unread_count,
        'total_count': total_count,
        'page_title': 'Centro Notifiche',
    }
    return render(request, 'app_3dmage_management/notifications.html', context)


@require_POST
@login_required
def clear_all_notifications(request):
    Notification.objects.filter(Q(alert_key__isnull=True) | Q(is_resolved=True)).delete()
    Notification.objects.filter(alert_key__isnull=False, is_resolved=False).update(
        is_dismissed=True,
        is_read=True,
    )
    invalidate_navbar_badges_cache()
    return redirect('notifications_dashboard')
