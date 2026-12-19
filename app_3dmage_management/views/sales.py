import csv
from decimal import Decimal
from django.shortcuts import render, get_object_or_404, redirect
from django.http import JsonResponse, HttpResponse
from django.views.decorators.http import require_POST
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from ..models import StockItem, PaymentMethod
from ..forms import SaleEditForm
from ..utils import year_date_range, get_distinct_years_for_date, build_querystring


def _get_filtered_sales(request):
    search_query = request.GET.get('q', '')
    sold_to_filter = request.GET.get('sold_to', '')
    payment_method_filter = request.GET.get('payment_method', '')
    notes_filter = request.GET.get('notes', '')
    start_date = request.GET.get('start_date', '')
    end_date = request.GET.get('end_date', '')

    current_year = timezone.now().year
    available_years = sorted(
        set(get_distinct_years_for_date(StockItem.objects.filter(status='SOLD', sold_at__isnull=False), 'sold_at'))
        | {current_year},
        reverse=True,
    )

    raw_year = request.GET.get('year')
    if raw_year is None:
        year_filter = 'all' if (start_date or end_date) else str(current_year)
    else:
        year_filter = raw_year.strip() or 'all'

    sort_by = request.GET.get('sort', 'sold_at')
    order = request.GET.get('order', 'desc')
    order_prefix = '-' if order == 'desc' else ''

    sold_items_query = (
        StockItem.objects.filter(status='SOLD')
        .with_net_values()
        .select_related('work_order__category', 'payment_method')
    )

    filter_summary_parts = []
    if year_filter != 'all' and year_filter.isdigit():
        y_start, y_end = year_date_range(int(year_filter))
        sold_items_query = sold_items_query.filter(sold_at__gte=y_start, sold_at__lt=y_end)
        filter_summary_parts.append(f'Anno: {year_filter}')

    if search_query:
        sold_items_query = sold_items_query.filter(name__icontains=search_query)
        filter_summary_parts.append(f'Nome: "{search_query}"')
    if sold_to_filter:
        sold_items_query = sold_items_query.filter(sold_to__icontains=sold_to_filter)
        filter_summary_parts.append(f'Venduto a: "{sold_to_filter}"')
    if payment_method_filter:
        if payment_method_filter == 'UNPAID':
            sold_items_query = sold_items_query.filter(payment_method__isnull=True)
            filter_summary_parts.append('Stato: DA PAGARE')
        elif payment_method_filter.isdigit():
            sold_items_query = sold_items_query.filter(payment_method_id=int(payment_method_filter))
            try:
                method_name = PaymentMethod.objects.get(id=int(payment_method_filter)).name
                filter_summary_parts.append(f'Metodo: {method_name}')
            except PaymentMethod.DoesNotExist:
                pass
    if notes_filter:
        sold_items_query = sold_items_query.filter(notes__icontains=notes_filter)
        filter_summary_parts.append(f'Note: "{notes_filter}"')
    if start_date:
        sold_items_query = sold_items_query.filter(sold_at__gte=start_date)
        filter_summary_parts.append(f'Da: {start_date}')
    if end_date:
        sold_items_query = sold_items_query.filter(sold_at__lte=end_date)
        filter_summary_parts.append(f'A: {end_date}')

    filter_summary = ", ".join(filter_summary_parts)
    filters_applied = bool(filter_summary_parts)

    valid_sort_fields = [
        'sold_at',
        'name',
        'quantity',
        'annotated_net_revenue',
        'annotated_production_cost',
        'annotated_net_profit',
        'sold_to',
    ]
    if sort_by not in valid_sort_fields:
        sort_by = 'sold_at'

    sold_items_ordered = sold_items_query.order_by(f'{order_prefix}{sort_by}', '-id')

    return {
        'sold_items_query': sold_items_query,
        'sold_items_ordered': sold_items_ordered,
        'available_years': available_years,
        'year_filter': year_filter,
        'search_query': search_query,
        'sold_to_filter': sold_to_filter,
        'payment_method_filter': payment_method_filter,
        'notes_filter': notes_filter,
        'start_date': start_date,
        'end_date': end_date,
        'sort_by': sort_by,
        'order': order,
        'filter_summary': filter_summary,
        'filters_applied': filters_applied,
    }


@login_required
def sales_dashboard(request):
    filtered = _get_filtered_sales(request)
    sold_items_query = filtered['sold_items_query']
    sold_items_ordered = filtered['sold_items_ordered']

    # Totali calcolati su tutto il queryset filtrato (prima della paginazione)
    sales_totals = sold_items_query.aggregate(
        total_sales=Coalesce(Sum('annotated_net_revenue'), Decimal('0.00')),
        total_production_cost=Coalesce(Sum('annotated_production_cost'), Decimal('0.00')),
    )
    total_sales = sales_totals['total_sales']
    total_profit = total_sales - sales_totals['total_production_cost']

    paginator = Paginator(sold_items_ordered, 50)
    sold_items = paginator.get_page(request.GET.get('page'))

    sort_querystring = build_querystring(request.GET, exclude=('sort', 'order', 'page'))
    page_querystring = build_querystring(request.GET, exclude=('page',))

    context = {
        'sold_items': sold_items,
        'page_title': 'Vendite',
        'all_payment_methods': PaymentMethod.objects.all(),
        'sale_edit_form': SaleEditForm(),
        'available_years': filtered['available_years'],
        'year_filter': filtered['year_filter'],
        'search_query': filtered['search_query'],
        'start_date': filtered['start_date'],
        'end_date': filtered['end_date'],
        'sold_to_filter': filtered['sold_to_filter'],
        'payment_method_filter': filtered['payment_method_filter'],
        'notes_filter': filtered['notes_filter'],
        'sort_by': filtered['sort_by'],
        'order': filtered['order'],
        'total_sales': total_sales,
        'total_profit': total_profit,
        'filter_summary': filtered['filter_summary'],
        'filters_applied': filtered['filters_applied'],
        'sort_querystring': sort_querystring,
        'page_querystring': page_querystring,
    }
    return render(request, 'app_3dmage_management/sales.html', context)


@login_required
def export_sales_csv(request):
    filtered = _get_filtered_sales(request)
    sold_items_ordered = filtered['sold_items_ordered']
    year_filter = filtered['year_filter']

    today = timezone.now().strftime("%Y-%m-%d")
    if year_filter != 'all' and year_filter.isdigit():
        filename = f'export_vendite_{year_filter}_{today}.csv'
    else:
        filename = f'export_vendite_{today}.csv'

    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    response.write('\ufeff'.encode('utf-8'))

    writer = csv.writer(response, delimiter=';')
    writer.writerow([
        'Data Vendita',
        'ID Oggetto',
        'ID Progetto Origine',
        'Categoria Progetto',
        'Oggetto',
        'Quantita',
        'Venduto a',
        'Metodo Pagamento',
        'Prezzo Unitario Lordo (€)',
        'Ricavo Lordo (€)',
        'Commissioni (€)',
        'Ricavo Netto (€)',
        'Costo Materiali (€)',
        'Costo Manodopera (€)',
        'Costo Totale (€)',
        'Profitto Netto (€)',
        'Note',
    ])

    for item in sold_items_ordered.iterator(chunk_size=500):
        gross_revenue = (item.sale_price or Decimal('0.00')) * item.quantity
        net_revenue = item.get_net_revenue()
        fees = gross_revenue - net_revenue
        net_profit = item.get_net_profit()

        writer.writerow([
            item.sold_at.strftime('%d/%m/%Y') if item.sold_at else '',
            item.custom_id or item.id,
            item.work_order.custom_id if item.work_order else 'N/A',
            item.work_order.category.name if item.work_order and item.work_order.category else 'N/A',
            item.name,
            item.quantity,
            item.sold_to,
            item.payment_method.name if item.payment_method else 'DA PAGARE',
            f'{item.sale_price:.2f}'.replace('.', ',') if item.sale_price is not None else '',
            f'{gross_revenue:.2f}'.replace('.', ','),
            f'{fees:.2f}'.replace('.', ','),
            f'{net_revenue:.2f}'.replace('.', ','),
            f'{item.material_cost:.2f}'.replace('.', ','),
            f'{item.labor_cost:.2f}'.replace('.', ','),
            f'{item.total_cost:.2f}'.replace('.', ','),
            f'{net_profit:.2f}'.replace('.', ','),
            item.notes,
        ])

    return response

@login_required
def get_sale_details(request, item_id):
    sale = get_object_or_404(StockItem.objects.select_related('work_order'), id=item_id, status='SOLD')
    data = {
        'id': sale.id,
        'item_custom_id': sale.custom_id,
        'project_id': sale.work_order.id if sale.work_order else None,
        'name': sale.name,
        'quantity': sale.quantity,
        'sold_at': sale.sold_at.strftime('%Y-%m-%d') if sale.sold_at else '',
        'sale_price': sale.sale_price,
        'payment_method': sale.payment_method.id if sale.payment_method else None,
        'sold_to': sale.sold_to,
        'notes': sale.notes,
        'total_cost': sale.material_cost + sale.labor_cost,
    }
    return JsonResponse(data)

@require_POST
@transaction.atomic
@login_required
def edit_sale(request, item_id):
    # Fetch the ORIGINAL sale instance
    sale = get_object_or_404(StockItem, id=item_id, status='SOLD')
    
    # CAPTURE OLD VALUES before the form modifies the instance!
    old_payment_method = sale.payment_method
    old_net_revenue = sale.get_net_revenue()

    form = SaleEditForm(request.POST, instance=sale)
    if form.is_valid():
        # 1. STORNA L'IMPORTO DAL VECCHIO METODO (Se esisteva)
        if old_payment_method:
            old_payment_method.refresh_from_db() # Cruciale per evitare dati vecchi
            old_payment_method.balance -= old_net_revenue
            old_payment_method.save()

        # 2. SALVA LE MODIFICHE ALLA VENDITA
        updated_sale = form.save()

        # 3. AGGIUNGI IL NUOVO IMPORTO AL NUOVO METODO (Se presente)
        if updated_sale.payment_method:
            new_method = updated_sale.payment_method
            new_method.refresh_from_db()
            net_amount = updated_sale.get_net_revenue()
            new_method.balance += net_amount
            new_method.save()

        return JsonResponse({'status': 'ok'})
    return JsonResponse({'status': 'error', 'errors': form.errors.as_json()}, status=400)


@require_POST
@transaction.atomic
@login_required
def reverse_sale(request, stock_item_id):
    sale_to_reverse = get_object_or_404(StockItem, id=stock_item_id, status='SOLD')

    if sale_to_reverse.payment_method:
        sale_to_reverse.payment_method.refresh_from_db()
        # Quando storniamo, dobbiamo togliere esattamente quanto abbiamo aggiunto (net revenue)
        net_to_reverse = sale_to_reverse.get_net_revenue()
        sale_to_reverse.payment_method.balance -= net_to_reverse
        sale_to_reverse.payment_method.save()

    existing_stock = StockItem.objects.filter(
        work_order=sale_to_reverse.work_order,
        custom_id=sale_to_reverse.custom_id,
        status='IN_STOCK'
    ).first()

    if existing_stock:
        existing_stock.quantity += sale_to_reverse.quantity
        existing_stock.material_cost += sale_to_reverse.material_cost
        existing_stock.save()
        sale_to_reverse.delete()
    else:
        sale_to_reverse.status = 'IN_STOCK'
        sale_to_reverse.sale_price = None
        sale_to_reverse.sold_at = None
        sale_to_reverse.payment_method = None
        sale_to_reverse.sold_to = ''
        sale_to_reverse.notes = ''
        sale_to_reverse.save()

    return redirect('inventory_dashboard')
