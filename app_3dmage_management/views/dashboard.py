from django.shortcuts import render
from django.http import HttpResponse
from django.db.models import (
    Sum, F, Q, Prefetch, Count, OuterRef, Subquery, DecimalField, prefetch_related_objects
)
from django.db.models.functions import Coalesce
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from decimal import Decimal

from ..models import WorkOrder, Category, Filament, FilamentUsage, get_app_version
from ..forms import WorkOrderForm, PrintFileForm, PrintFileEditForm
from ..utils import year_datetime_range, get_distinct_years_for_datetime


@login_required
def project_dashboard(request):
    current_server_version = get_app_version()
    is_htmx = bool(request.headers.get('HX-Request'))

    if is_htmx:
        client_version = request.GET.get('v')
        if client_version and client_version == current_server_version:
            return HttpResponse(status=204)

    # Determina la vista corrente (active o completed)
    view_mode = request.GET.get('view', 'active')

    # CALCOLO CONTATORI (singola query aggregata)
    counts = WorkOrder.objects.exclude(status='DONE').aggregate(
        active_count=Count('id'),
        todo_count=Count('id', filter=Q(status='TODO'))
    )
    active_count = counts['active_count'] or 0
    todo_count = counts['todo_count'] or 0

    # Filtri per Ordini Attivi
    search_query = request.GET.get('q', '')
    status_filter = request.GET.get('status', '')
    category_filter = request.GET.get('category', '')

    # Filtri per Ordini Completati
    completed_search_query = request.GET.get('q_completed', '')
    completed_year_filter = request.GET.get('year_completed', '')
    completed_category_filter = request.GET.get('category_completed', '')
    completed_filament_filter = request.GET.get('filament_completed', '')

    active_filters_applied = bool(search_query or status_filter or category_filter)
    completed_filters_applied = bool(
        completed_search_query or completed_year_filter or completed_category_filter or completed_filament_filter
    )

    all_work_orders = WorkOrder.objects.select_related('category', 'locked_by')

    active_projects = []
    completed_projects = []
    completed_project_years = []
    sort_active = 'priority'
    order_active = 'asc'
    sort_completed = 'completed_at'
    order_completed = 'desc'

    # --- Gestione Ordini Attivi ---
    if view_mode == 'active':
        sort_active = request.GET.get('sort_active', 'priority')
        order_active = request.GET.get('order_active', 'asc')
        order_prefix_active = '-' if order_active == 'desc' else ''

        active_projects_query = all_work_orders.exclude(status='DONE').with_annotations(include_material_cost=False)

        if search_query:
            q_filter = Q(name__icontains=search_query) | Q(custom_id__icontains=search_query)
            if search_query.isdigit():
                q_filter |= Q(id=int(search_query))
            active_projects_query = active_projects_query.filter(q_filter)
        if status_filter:
            active_projects_query = active_projects_query.filter(status=status_filter)
        if category_filter:
            active_projects_query = active_projects_query.filter(category_id=category_filter)

        valid_sort_fields_active = [
            'name', 'priority', 'status', 'progress',
            'remaining_print_time_seconds', 'total_print_time_seconds',
            'category__name', 'delivery_date'
        ]
        if sort_active not in valid_sort_fields_active:
            sort_active = 'name'

        sort_field = f'{order_prefix_active}{sort_active}'
        if sort_active == 'priority':
            sort_field = f'{order_prefix_active}priority_order'
        elif sort_active == 'progress':
            sort_field = f'{order_prefix_active}progress_percentage_value'
        elif sort_active == 'delivery_date':
            if order_active == 'asc':
                sort_field = F('delivery_date').asc(nulls_last=True)
            else:
                sort_field = F('delivery_date').desc(nulls_last=True)

        active_projects = active_projects_query.order_by(sort_field)

        if is_htmx:
            return render(request, 'app_3dmage_management/partials/work_order_table_active.html', {
                'view_mode': view_mode,
                'active_projects': active_projects,
                'active_count': active_count,
                'todo_count': todo_count,
                'search_query': search_query,
                'status_filter': status_filter,
                'category_filter': category_filter,
                'sort_active': sort_active,
                'order_active': order_active,
                'server_version': current_server_version,
            })

    # --- Gestione Ordini Completati ---
    elif view_mode == 'completed':
        sort_completed = request.GET.get('sort_completed', 'completed_at')
        order_completed = request.GET.get('order_completed', 'desc')
        order_prefix_completed = '-' if order_completed == 'desc' else ''

        completed_qs = all_work_orders.filter(status='DONE')

        if completed_search_query:
            q_filter_completed = Q(name__icontains=completed_search_query) | Q(custom_id__icontains=completed_search_query)
            if completed_search_query.isdigit():
                q_filter_completed |= Q(id=int(completed_search_query))
            completed_qs = completed_qs.filter(q_filter_completed)

        if completed_year_filter and completed_year_filter.isdigit():
            dt_start, dt_end = year_datetime_range(int(completed_year_filter))
            completed_qs = completed_qs.filter(completed_at__gte=dt_start, completed_at__lt=dt_end)
        if completed_category_filter:
            completed_qs = completed_qs.filter(category_id=completed_category_filter)
        if completed_filament_filter:
            completed_qs = completed_qs.filter(
                print_files__filament_usages__spool__filament_id=completed_filament_filter
            ).distinct()

        valid_sort_fields_completed = [
            'name', 'completed_at', 'total_print_time_seconds',
            'annotated_material_cost', 'category__name', 'total_grams_used'
        ]
        if sort_completed not in valid_sort_fields_completed:
            sort_completed = 'completed_at'

        total_grams_sub = FilamentUsage.objects.filter(
            print_file__work_order=OuterRef('pk')
        ).values('print_file__work_order').annotate(
            total=Sum('grams_used')
        ).values('total')

        filament_prefetch = Prefetch(
            'print_files__filament_usages',
            queryset=FilamentUsage.objects.select_related('spool__filament'),
            to_attr='detailed_filament_usages'
        )

        # Paginazione PRIMA del prefetch e del ciclo Python
        if sort_completed in ('completed_at', 'name', 'category__name'):
            ordered_qs = completed_qs.order_by(f'{order_prefix_completed}{sort_completed}')
            paginator = Paginator(ordered_qs, 25)
            page_obj = paginator.get_page(request.GET.get('page'))
            page_ids = [wo.id for wo in page_obj.object_list]
            if page_ids:
                hydrated_by_id = {
                    wo.id: wo
                    for wo in all_work_orders.filter(id__in=page_ids)
                    .with_annotations(include_material_cost=True)
                    .annotate(
                        total_grams_used=Coalesce(
                            Subquery(total_grams_sub, output_field=DecimalField(max_digits=12, decimal_places=2)),
                            Decimal('0.00'),
                            output_field=DecimalField(max_digits=12, decimal_places=2),
                        )
                    )
                    .prefetch_related(filament_prefetch)
                }
                page_obj.object_list = [hydrated_by_id[pk] for pk in page_ids if pk in hydrated_by_id]
        else:
            annotated_qs = completed_qs.with_annotations(include_material_cost=True).annotate(
                total_grams_used=Coalesce(
                    Subquery(total_grams_sub, output_field=DecimalField(max_digits=12, decimal_places=2)),
                    Decimal('0.00'),
                    output_field=DecimalField(max_digits=12, decimal_places=2),
                )
            ).order_by(f'{order_prefix_completed}{sort_completed}')
            paginator = Paginator(annotated_qs, 25)
            page_obj = paginator.get_page(request.GET.get('page'))
            items = list(page_obj.object_list)
            if items:
                prefetch_related_objects(items, filament_prefetch)
            page_obj.object_list = items

        for wo in page_obj.object_list:
            usages = {}
            for pf in wo.print_files.all():
                for usage in getattr(pf, 'detailed_filament_usages', []):
                    if usage.spool and usage.spool.filament:
                        filament = usage.spool.filament
                        if filament.id not in usages:
                            usages[filament.id] = {
                                'name': str(filament),
                                'color_hex': filament.color_hex,
                            }
            wo.filament_summary_details = list(usages.values())

        completed_projects = page_obj

        if is_htmx:
            return render(request, 'app_3dmage_management/partials/work_order_table_completed_rows.html', {
                'view_mode': view_mode,
                'completed_projects': completed_projects,
                'completed_search_query': completed_search_query,
                'completed_year_filter': completed_year_filter,
                'completed_category_filter': completed_category_filter,
                'completed_filament_filter': completed_filament_filter,
                'sort_completed': sort_completed,
                'order_completed': order_completed,
                'server_version': current_server_version,
            })

        completed_project_years = get_distinct_years_for_datetime(
            WorkOrder.objects.filter(status='DONE', completed_at__isnull=False),
            'completed_at'
        )

    all_filaments = (
        Filament.objects.all().order_by('material', 'brand', 'color_name')
        if view_mode == 'completed'
        else []
    )

    context = {
        'view_mode': view_mode,
        'active_projects': active_projects,
        'completed_projects': completed_projects,
        'active_count': active_count,
        'todo_count': todo_count,
        'all_categories': Category.objects.all(),
        'all_filaments': all_filaments,
        'all_statuses': WorkOrder.Status.choices,
        'project_form': WorkOrderForm(),
        'add_print_file_form': PrintFileForm(),
        'edit_print_file_form': PrintFileEditForm(),
        'page_title': 'Ordini di Lavoro',
        'current_view': 'table',
        'search_query': search_query,
        'status_filter': status_filter,
        'category_filter': category_filter,
        'active_filters_applied': active_filters_applied,
        'sort_active': sort_active,
        'order_active': order_active,
        'completed_search_query': completed_search_query,
        'completed_year_filter': completed_year_filter,
        'completed_category_filter': completed_category_filter,
        'completed_filament_filter': completed_filament_filter,
        'completed_filters_applied': completed_filters_applied,
        'completed_project_years': completed_project_years,
        'sort_completed': sort_completed,
        'order_completed': order_completed,
        'server_version': current_server_version,
    }

    return render(request, 'app_3dmage_management/work_order_dashboard.html', context)


@login_required
def project_kanban_board(request):
    statuses_to_show = [status for status in WorkOrder.Status.choices if status[0] != 'DONE']
    active_orders = list(
        WorkOrder.objects.exclude(status='DONE').with_annotations(include_material_cost=False)
    )
    orders_by_status = {status_id: [] for status_id, _ in statuses_to_show}
    for order in active_orders:
        if order.status in orders_by_status:
            orders_by_status[order.status].append(order)

    kanban_columns = [
        {'status_id': status_id, 'status_name': status_name, 'projects': orders_by_status[status_id]}
        for status_id, status_name in statuses_to_show
    ]
    context = {
        'kanban_columns': kanban_columns,
        'project_form': WorkOrderForm(),
        'print_file_form': PrintFileForm(),
        'page_title': 'Ordini di Lavoro',
        'current_view': 'kanban',
    }
    return render(request, 'app_3dmage_management/kanban_board.html', context)


@login_required
def project_gantt_board(request):
    import json
    import datetime

    active_orders = (
        WorkOrder.objects.filter(status__in=[WorkOrder.Status.TODO, WorkOrder.Status.PRINTING])
        .with_annotations(include_material_cost=False)
        .order_by('created_at')
    )

    gantt_tasks = []
    for order in active_orders:
        start_date = order.created_at.strftime('%Y-%m-%d')

        if order.delivery_date:
            end_date = order.delivery_date.strftime('%Y-%m-%d')
        else:
            end_date = (order.created_at + datetime.timedelta(days=3)).strftime('%Y-%m-%d')

        progress = order.progress_percentage

        css_class = 'bar-todo'
        if order.status == WorkOrder.Status.PRINTING:
            css_class = 'bar-printing'

        if order.priority == WorkOrder.Priority.URGENT:
            css_class += ' bar-urgent'

        gantt_tasks.append({
            'id': str(order.id),
            'name': order.name,
            'start': start_date,
            'end': end_date,
            'progress': float(progress),
            'custom_class': css_class
        })

    context = {
        'page_title': 'Gantt Ordini',
        'current_view': 'gantt',
        'gantt_tasks_json': json.dumps(gantt_tasks),
    }
    return render(request, 'app_3dmage_management/gantt_board.html', context)
