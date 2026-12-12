import datetime
from collections import defaultdict
from decimal import Decimal
from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.db.models import (
    Sum, Count, Q, F, Case, When, Value, DecimalField, BigIntegerField, ExpressionWrapper
)
from django.db.models.functions import Coalesce, Cast, TruncMonth
from django.utils import timezone

from ..models import Printer, PrintFile, FilamentUsage, Filament, get_global_setting
from ..utils import year_datetime_range, get_distinct_years_for_datetime


@login_required
def statistics_dashboard(request):
    printer_filter = request.GET.get('printer', '')

    current_year = timezone.now().year
    available_years = sorted(
        set(get_distinct_years_for_datetime(PrintFile.objects.all(), 'created_at')) | {current_year},
        reverse=True,
    )

    if 'year' not in request.GET:
        year_filter = str(current_year)
    else:
        year_filter = request.GET.get('year', '').strip() or 'all'

    if year_filter != 'all' and year_filter.isdigit():
        selected_year = int(year_filter)
    else:
        selected_year = 'all'

    printers = Printer.objects.all().order_by('name')

    print_files = PrintFile.objects.all()
    usage_qs = FilamentUsage.objects.filter(print_file__status__in=['DONE', 'FAILED'])

    if selected_year != 'all':
        dt_start, dt_end = year_datetime_range(selected_year)
        print_files = print_files.filter(created_at__gte=dt_start, created_at__lt=dt_end)
        usage_qs = usage_qs.filter(print_file__created_at__gte=dt_start, print_file__created_at__lt=dt_end)

    if printer_filter and printer_filter.isdigit():
        printer_id_int = int(printer_filter)
        print_files = print_files.filter(printer_id=printer_id_int)
        usage_qs = usage_qs.filter(print_file__printer_id=printer_id_int)

    cost_kwh = get_global_setting('electricity_cost_kwh', Decimal('0.25'))
    wear_cost_per_hour = get_global_setting('wear_tear_coefficient', Decimal('0.10'))

    # 1. KPI + tempo + elettricità + usura in una singola query SQL aggregata
    watt_seconds_expr = ExpressionWrapper(
        F('print_time_seconds') * F('printer__power_consumption'),
        output_field=BigIntegerField(),
    )
    kpis = print_files.aggregate(
        total_prints=Count('id'),
        successful_prints=Count('id', filter=Q(status='DONE')),
        failed_prints=Count('id', filter=Q(status='FAILED')),
        active_prints=Count('id', filter=Q(status__in=['TODO', 'PRINTING'])),
        total_done_seconds=Coalesce(Sum('print_time_seconds', filter=Q(status='DONE')), 0),
        total_completed_seconds=Coalesce(Sum('print_time_seconds', filter=Q(status__in=['DONE', 'FAILED'])), 0),
        total_watt_seconds=Coalesce(
            Sum(
                watt_seconds_expr,
                filter=Q(
                    status__in=['DONE', 'FAILED'],
                    printer__isnull=False,
                    printer__power_consumption__gt=0,
                ),
            ),
            0,
            output_field=BigIntegerField(),
        ),
    )

    total_prints = kpis['total_prints'] or 0
    successful_prints = kpis['successful_prints'] or 0
    failed_prints = kpis['failed_prints'] or 0
    active_prints = kpis['active_prints'] or 0

    total_valid = successful_prints + failed_prints
    success_rate = (successful_prints / total_valid * 100) if total_valid > 0 else 0

    total_seconds = kpis['total_done_seconds'] or 0
    h = total_seconds // 3600
    m = (total_seconds % 3600) // 60
    total_time_formatted = f"{h} ore {m} min"

    total_electricity_cost = (Decimal(kpis['total_watt_seconds']) / Decimal('3600000')) * cost_kwh
    total_wear_tear_cost = (Decimal(kpis['total_completed_seconds']) / Decimal('3600')) * wear_cost_per_hour

    # 2. Distribuzione materiali + grammi totali + costo materiale in 1 query SQL
    usage_cost_expr = Case(
        When(
            spool__initial_weight_g__gt=0,
            then=ExpressionWrapper(
                F('grams_used') * F('spool__cost')
                / Cast('spool__initial_weight_g', DecimalField(max_digits=12, decimal_places=2)),
                output_field=DecimalField(max_digits=16, decimal_places=6),
            ),
        ),
        default=Value(Decimal('0.00')),
        output_field=DecimalField(max_digits=16, decimal_places=6),
    )
    material_rows = (
        usage_qs.values('spool__filament__material')
        .annotate(
            grams=Coalesce(Sum('grams_used'), Decimal('0.00')),
            mat_cost=Coalesce(
                Sum(usage_cost_expr),
                Decimal('0.00'),
                output_field=DecimalField(max_digits=16, decimal_places=6),
            ),
        )
    )

    material_distribution = {choice[0]: 0.0 for choice in Filament.MATERIAL_CHOICES}
    total_grams = 0.0
    total_material_cost = Decimal('0.00')
    for row in material_rows:
        mat = row['spool__filament__material']
        grams_val = float(row['grams'] or 0)
        total_grams += grams_val
        total_material_cost += Decimal(str(row['mat_cost'] or '0'))
        if mat:
            material_distribution[mat] = material_distribution.get(mat, 0.0) + grams_val

    total_cost = total_material_cost + total_electricity_cost + total_wear_tear_cost
    total_kg = total_grams / 1000.0

    # 3. Stampe per stampante
    printer_counts = print_files.values('printer__name').annotate(count=Count('id')).order_by('-count')
    printer_labels = [p['printer__name'] or 'N/D' for p in printer_counts]
    printer_values = [p['count'] for p in printer_counts]

    # 4 & 5. Aggregazione mensile SQL (tzinfo=UTC per evitare CONVERT_TZ su MySQL)
    monthly_data = defaultdict(lambda: {'count': 0, 'cost': Decimal('0.00'), 'grams': 0.0})

    monthly_print_rows = (
        print_files.filter(status__in=['DONE', 'FAILED'])
        .annotate(month=TruncMonth('created_at', tzinfo=datetime.timezone.utc))
        .values('month')
        .annotate(
            count=Count('id'),
            completed_seconds=Coalesce(Sum('print_time_seconds'), 0),
            watt_seconds=Coalesce(
                Sum(
                    watt_seconds_expr,
                    filter=Q(printer__isnull=False, printer__power_consumption__gt=0),
                ),
                0,
                output_field=BigIntegerField(),
            ),
        )
    )
    for row in monthly_print_rows:
        month_dt = row['month']
        if not month_dt:
            continue
        month_key = month_dt.strftime('%Y-%m')
        elec = (Decimal(row['watt_seconds']) / Decimal('3600000')) * cost_kwh
        wear = (Decimal(row['completed_seconds']) / Decimal('3600')) * wear_cost_per_hour
        monthly_data[month_key]['count'] += row['count']
        monthly_data[month_key]['cost'] += elec + wear

    monthly_usage_rows = (
        usage_qs.annotate(month=TruncMonth('print_file__created_at', tzinfo=datetime.timezone.utc))
        .values('month')
        .annotate(
            grams=Coalesce(Sum('grams_used'), Decimal('0.00')),
            mat_cost=Coalesce(
                Sum(usage_cost_expr),
                Decimal('0.00'),
                output_field=DecimalField(max_digits=16, decimal_places=6),
            ),
        )
    )
    for row in monthly_usage_rows:
        month_dt = row['month']
        if not month_dt:
            continue
        month_key = month_dt.strftime('%Y-%m')
        monthly_data[month_key]['cost'] += Decimal(str(row['mat_cost'] or '0'))
        monthly_data[month_key]['grams'] += float(row['grams'] or 0)

    sorted_months = sorted(monthly_data.keys())
    monthly_labels = [f"{m.split('-')[1]}/{m.split('-')[0]}" for m in sorted_months]
    monthly_print_counts = [monthly_data[m]['count'] for m in sorted_months]
    monthly_costs = [float(monthly_data[m]['cost']) for m in sorted_months]
    monthly_kg = [monthly_data[m]['grams'] / 1000.0 for m in sorted_months]

    material_distribution_kg = {k: round(v / 1000.0, 3) for k, v in material_distribution.items()}

    context = {
        'page_title': 'Statistiche',
        'available_years': available_years,
        'selected_year': selected_year,
        'printers': printers,
        'selected_printer': int(printer_filter) if printer_filter.isdigit() else None,

        # KPI values
        'total_prints': total_prints,
        'successful_prints': successful_prints,
        'failed_prints': failed_prints,
        'active_prints': active_prints,
        'success_rate': round(success_rate, 1),
        'total_time_formatted': total_time_formatted,
        'total_kg': round(total_kg, 2),
        'total_cost': round(total_cost, 2),
        'total_material_cost': round(total_material_cost, 2),
        'total_electricity_cost': round(total_electricity_cost, 2),
        'total_wear_tear_cost': round(total_wear_tear_cost, 2),

        # Charts data
        'chart_status_data': [successful_prints, failed_prints, active_prints],
        'chart_material_labels': list(material_distribution_kg.keys()),
        'chart_material_values': list(material_distribution_kg.values()),
        'chart_printer_labels': printer_labels,
        'chart_printer_values': printer_values,
        'chart_monthly_labels': monthly_labels,
        'chart_monthly_print_counts': monthly_print_counts,
        'chart_monthly_costs': monthly_costs,
        'chart_monthly_kg': monthly_kg,
    }

    return render(request, 'app_3dmage_management/statistics.html', context)
