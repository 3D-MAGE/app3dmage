import datetime
from decimal import Decimal
from django.shortcuts import render, redirect, get_object_or_404
from django.http import JsonResponse
from django.views.decorators.http import require_POST
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator, Page
from django.db import transaction
from django.db.models import Sum, Count, Q
from django.forms.models import model_to_dict
from django.utils import timezone

from ..models import StockItem, Expense, ExpenseCategory, PaymentMethod, Transfer
from ..forms import ExpenseForm, ManualIncomeForm, TransferForm, CorrectBalanceForm
from ..utils import year_date_range, get_distinct_years_for_date, build_querystring


class _CountedPaginator(Paginator):
    def __init__(self, total_count, per_page):
        super().__init__([], per_page)
        self._total_count = total_count

    @property
    def count(self):
        return self._total_count

@login_required
def accounting_dashboard(request):
    search_query = request.GET.get('q', '')
    payment_method_filter = request.GET.get('payment_method', '')
    category_filter = request.GET.get('category', '')
    active_tab = request.GET.get('tab', 'all')
    if active_tab not in ('all', 'income', 'expenses', 'transfers'):
        active_tab = 'all'

    current_year = timezone.now().year
    income_years = get_distinct_years_for_date(
        StockItem.objects.filter(status='SOLD', sold_at__isnull=False, payment_method__isnull=False),
        'sold_at'
    )
    expense_years = get_distinct_years_for_date(Expense.objects.all(), 'expense_date')
    transfer_years = get_distinct_years_for_date(Transfer.objects.all(), 'transfer_date')
    available_years = sorted(
        set(income_years) | set(expense_years) | set(transfer_years) | {current_year},
        reverse=True
    )

    if 'year' not in request.GET:
        year_filter = str(current_year)
    else:
        raw_year = request.GET.get('year', '').strip()
        if raw_year.isdigit() and 1 <= int(raw_year) <= 9998:
            year_filter = raw_year
        else:
            year_filter = 'all'

    year_period_label = 'Tutti gli anni' if year_filter == 'all' else year_filter
    year_quick_options = [
        {
            'value': 'all',
            'label': 'Tutti',
            'is_active': year_filter == 'all',
            'qs': build_querystring(
                request.GET,
                exclude=('all_page', 'income_page', 'expense_page', 'transfer_page'),
                overrides={'year': 'all'},
            ),
        },
        *[
            {
                'value': str(y),
                'label': str(y),
                'is_active': year_filter == str(y),
                'qs': build_querystring(
                    request.GET,
                    exclude=('all_page', 'income_page', 'expense_page', 'transfer_page'),
                    overrides={'year': y},
                ),
            }
            for y in available_years
        ],
    ]

    income_items_query = StockItem.objects.filter(status='SOLD', payment_method__isnull=False)
    if search_query:
        income_items_query = income_items_query.filter(
            Q(name__icontains=search_query)
            | Q(notes__icontains=search_query)
            | Q(sold_to__icontains=search_query)
        )

    expenses_query = Expense.objects.select_related('category', 'payment_method')
    if search_query:
        expenses_query = expenses_query.filter(
            Q(description__icontains=search_query) | Q(notes__icontains=search_query)
        )

    transfers_query = Transfer.objects.select_related('source', 'destination')
    if search_query:
        transfers_query = transfers_query.filter(
            Q(notes__icontains=search_query)
            | Q(source__name__icontains=search_query)
            | Q(destination__name__icontains=search_query)
        )

    if year_filter != 'all' and year_filter.isdigit():
        y_start, y_end = year_date_range(int(year_filter))
        income_items_query = income_items_query.filter(sold_at__gte=y_start, sold_at__lt=y_end)
        expenses_query = expenses_query.filter(expense_date__gte=y_start, expense_date__lt=y_end)
        transfers_query = transfers_query.filter(transfer_date__gte=y_start, transfer_date__lt=y_end)
    if payment_method_filter:
        income_items_query = income_items_query.filter(payment_method_id=payment_method_filter)
        expenses_query = expenses_query.filter(payment_method_id=payment_method_filter)
        transfers_query = transfers_query.filter(
            Q(source_id=payment_method_filter) | Q(destination_id=payment_method_filter)
        )

    if category_filter:
        expenses_query = expenses_query.filter(category_id=category_filter)

    income_items_qs = income_items_query.with_net_values().select_related('payment_method').order_by('-sold_at', '-id')
    expenses_qs = expenses_query.order_by('-expense_date', '-id')
    transfers_qs = transfers_query.order_by('-transfer_date', '-id')

    income_agg = income_items_qs.aggregate(total=Sum('annotated_net_revenue'), count=Count('id'))
    expense_agg = expenses_qs.aggregate(total=Sum('amount'), count=Count('id'))
    transfer_agg = transfers_qs.aggregate(total=Sum('amount'), count=Count('id'))

    total_income = income_agg['total'] or Decimal('0.00')
    total_expenses = expense_agg['total'] or Decimal('0.00')
    total_transfers = transfer_agg['total'] or Decimal('0.00')

    income_count = income_agg['count'] or 0
    expenses_count = expense_agg['count'] or 0
    transfers_count = transfer_agg['count'] or 0
    all_movements_count = income_count + expenses_count + transfers_count

    profit = total_income - total_expenses

    payment_methods = list(PaymentMethod.objects.all())
    total_cash = sum((pm.balance for pm in payment_methods), Decimal('0.00'))

    for pm in payment_methods:
        pm.is_selected = bool(payment_method_filter and str(pm.id) == str(payment_method_filter))
        pm.filter_qs = build_querystring(
            request.GET,
            exclude=('all_page', 'income_page', 'expense_page', 'transfer_page'),
            overrides={'payment_method': None if pm.is_selected else pm.id},
        )

    page_size = 50
    income_items = None
    expenses = None
    transfers = None
    all_movements = None

    if active_tab == 'income':
        income_items = Paginator(income_items_qs, page_size).get_page(request.GET.get('income_page'))
    elif active_tab == 'expenses':
        expenses = Paginator(expenses_qs, page_size).get_page(request.GET.get('expense_page'))
    elif active_tab == 'transfers':
        transfers = Paginator(transfers_qs, page_size).get_page(request.GET.get('transfer_page'))
    elif active_tab == 'all':
        num_pages = max(1, (all_movements_count + page_size - 1) // page_size)
        raw_page = request.GET.get('all_page')
        try:
            page_num = int(raw_page)
        except (TypeError, ValueError):
            page_num = 1
        page_num = max(1, min(page_num, num_pages))

        fetch_limit = page_num * page_size
        all_movements_list = []

        for item in income_items_qs.values(
            'id', 'sold_at', 'name', 'sold_to', 'payment_method__name', 'notes', 'annotated_net_revenue'
        )[:fetch_limit]:
            all_movements_list.append({
                'type': 'income',
                'id': item['id'],
                'date': item['sold_at'],
                'title': item['name'],
                'subtitle': item['sold_to'],
                'payment_method_name': item['payment_method__name'] or '-',
                'category_name': None,
                'notes': item['notes'],
                'amount': item['annotated_net_revenue'],
                'direction': 'in',
                'row_action': 'reverse',
            })
        for exp in expenses_qs.values(
            'id', 'expense_date', 'description', 'payment_method__name', 'category__name', 'notes', 'amount'
        )[:fetch_limit]:
            all_movements_list.append({
                'type': 'expense',
                'id': exp['id'],
                'date': exp['expense_date'],
                'title': exp['description'],
                'subtitle': None,
                'payment_method_name': exp['payment_method__name'] or '-',
                'category_name': exp['category__name'],
                'notes': exp['notes'],
                'amount': exp['amount'],
                'direction': 'out',
                'row_action': 'edit-expense',
            })
        for tr in transfers_qs.values(
            'id', 'transfer_date', 'source_id', 'source__name', 'destination_id', 'destination__name', 'notes', 'amount'
        )[:fetch_limit]:
            source_name = tr['source__name'] or '?'
            dest_name = tr['destination__name'] or '?'
            if payment_method_filter and str(tr['source_id']) == str(payment_method_filter):
                direction = 'transfer_out'
            elif payment_method_filter and str(tr['destination_id']) == str(payment_method_filter):
                direction = 'transfer_in'
            else:
                direction = 'transfer'
            all_movements_list.append({
                'type': 'transfer',
                'id': tr['id'],
                'date': tr['transfer_date'],
                'title': f"{source_name} → {dest_name}",
                'source_name': source_name,
                'destination_name': dest_name,
                'subtitle': None,
                'payment_method_name': None,
                'category_name': None,
                'notes': tr['notes'],
                'amount': tr['amount'],
                'direction': direction,
                'row_action': 'edit-transfer',
            })
        all_movements_list.sort(key=lambda m: (m['date'] or datetime.date.min, m['id']), reverse=True)
        start = (page_num - 1) * page_size
        page_items = all_movements_list[start:start + page_size]
        all_movements = Page(page_items, page_num, _CountedPaginator(all_movements_count, page_size))

    clear_payment_method_qs = build_querystring(
        request.GET,
        exclude=('all_page', 'income_page', 'expense_page', 'transfer_page'),
        overrides={'payment_method': None},
    )
    tab_all_qs = build_querystring(
        request.GET,
        exclude=('all_page', 'income_page', 'expense_page', 'transfer_page'),
        overrides={'tab': 'all'},
    )
    tab_income_qs = build_querystring(
        request.GET,
        exclude=('all_page', 'income_page', 'expense_page', 'transfer_page'),
        overrides={'tab': 'income'},
    )
    tab_expenses_qs = build_querystring(
        request.GET,
        exclude=('all_page', 'income_page', 'expense_page', 'transfer_page'),
        overrides={'tab': 'expenses'},
    )
    tab_transfers_qs = build_querystring(
        request.GET,
        exclude=('all_page', 'income_page', 'expense_page', 'transfer_page'),
        overrides={'tab': 'transfers'},
    )

    all_page_querystring = build_querystring(request.GET, exclude=('all_page',), overrides={'tab': 'all'})
    income_page_querystring = build_querystring(request.GET, exclude=('income_page',), overrides={'tab': 'income'})
    expense_page_querystring = build_querystring(request.GET, exclude=('expense_page',), overrides={'tab': 'expenses'})
    transfer_page_querystring = build_querystring(request.GET, exclude=('transfer_page',), overrides={'tab': 'transfers'})

    context = {
        'active_tab': active_tab,
        'all_movements': all_movements,
        'income_items': income_items,
        'total_income': total_income,
        'expenses': expenses,
        'total_expenses': total_expenses,
        'transfers': transfers,
        'total_transfers': total_transfers,
        'income_count': income_count,
        'expenses_count': expenses_count,
        'transfers_count': transfers_count,
        'all_movements_count': all_movements_count,
        'payment_methods': payment_methods,
        'all_payment_methods': payment_methods,
        'all_expense_categories': ExpenseCategory.objects.all(),
        'profit': profit,
        'total_cash': total_cash,
        'expense_form': ExpenseForm(),
        'manual_income_form': ManualIncomeForm(),
        'transfer_form': TransferForm(),
        'correct_balance_form': CorrectBalanceForm(),
        'available_years': available_years,
        'year_quick_options': year_quick_options,
        'year_period_label': year_period_label,
        'search_query': search_query,
        'year_filter': year_filter,
        'payment_method_filter': payment_method_filter,
        'category_filter': category_filter,
        'clear_payment_method_qs': clear_payment_method_qs,
        'tab_all_qs': tab_all_qs,
        'tab_income_qs': tab_income_qs,
        'tab_expenses_qs': tab_expenses_qs,
        'tab_transfers_qs': tab_transfers_qs,
        'all_page_querystring': all_page_querystring,
        'income_page_querystring': income_page_querystring,
        'expense_page_querystring': expense_page_querystring,
        'transfer_page_querystring': transfer_page_querystring,
        'page_title': 'Contabilità',
    }
    return render(request, 'app_3dmage_management/accounting.html', context)


@require_POST
@transaction.atomic
@login_required
def add_manual_income(request):
    form = ManualIncomeForm(request.POST)
    if form.is_valid():
        income = form.save(commit=False)
        income.status = 'SOLD'
        income.quantity = 1
        income.material_cost = 0
        if income.payment_method and income.sale_price:
            income.save() # Salviamo per avere l'ID e i campi impostati
            income.payment_method.refresh_from_db()
            income.payment_method.balance += income.get_net_revenue()
            income.payment_method.save()
        else:
            income.save()
    return redirect('accounting_dashboard')

@require_POST
@login_required
@transaction.atomic
def add_expense(request):
    form = ExpenseForm(request.POST)
    if form.is_valid():
        expense = form.save(commit=False)
        if expense.payment_method and expense.amount:
            payment_method = PaymentMethod.objects.select_for_update().get(id=expense.payment_method.id)
            payment_method.balance -= expense.amount
            payment_method.save()
        expense.save()
    return redirect('accounting_dashboard')

@require_POST
@login_required
@transaction.atomic
def transfer_funds(request):
    data = request.POST.copy()
    if 'amount' in data and ',' in str(data['amount']):
        data['amount'] = str(data['amount']).replace(',', '.')

    form = TransferForm(data)
    if form.is_valid():
        amount = form.cleaned_data['amount']
        source = form.cleaned_data['source']
        destination = form.cleaned_data['destination']

        pms = {
            pm.id: pm
            for pm in PaymentMethod.objects.select_for_update()
            .filter(id__in=sorted([source.id, destination.id]))
            .order_by('id')
        }
        pms[source.id].balance -= amount
        pms[destination.id].balance += amount
        pms[source.id].save()
        pms[destination.id].save()
        form.save()
    return redirect('accounting_dashboard')


@login_required
def get_transfer_details(request, transfer_id):
    transfer = get_object_or_404(Transfer, id=transfer_id)
    return JsonResponse({
        'id': transfer.id,
        'source': transfer.source_id,
        'destination': transfer.destination_id,
        'amount': str(transfer.amount),
        'transfer_date': transfer.transfer_date.strftime('%Y-%m-%d') if transfer.transfer_date else '',
        'notes': transfer.notes,
    })


@require_POST
@login_required
@transaction.atomic
def edit_transfer(request, transfer_id):
    transfer = get_object_or_404(Transfer, id=transfer_id)
    old_source_id = transfer.source_id
    old_dest_id = transfer.destination_id
    old_amount = transfer.amount

    data = request.POST.copy()
    if 'amount' in data and ',' in str(data['amount']):
        data['amount'] = str(data['amount']).replace(',', '.')

    form = TransferForm(data, instance=transfer)
    if form.is_valid():
        new_source = form.cleaned_data['source']
        new_dest = form.cleaned_data['destination']
        new_amount = form.cleaned_data['amount']

        pm_ids = sorted({
            pid for pid in (
                old_source_id,
                old_dest_id,
                new_source.id if new_source else None,
                new_dest.id if new_dest else None,
            ) if pid is not None
        })
        pms = {
            pm.id: pm
            for pm in PaymentMethod.objects.select_for_update().filter(id__in=pm_ids).order_by('id')
        }

        if old_source_id and old_source_id in pms:
            pms[old_source_id].balance += old_amount
        if old_dest_id and old_dest_id in pms:
            pms[old_dest_id].balance -= old_amount

        form.save()

        if new_source and new_source.id in pms:
            pms[new_source.id].balance -= new_amount
        if new_dest and new_dest.id in pms:
            pms[new_dest.id].balance += new_amount

        for pm in pms.values():
            pm.save()

        return JsonResponse({'status': 'ok'})
    return JsonResponse({'status': 'error', 'errors': form.errors.as_json()}, status=400)


@require_POST
@login_required
@transaction.atomic
def delete_transfer(request, transfer_id):
    transfer = get_object_or_404(Transfer, id=transfer_id)
    pm_ids = sorted({pid for pid in (transfer.source_id, transfer.destination_id) if pid is not None})
    pms = {
        pm.id: pm
        for pm in PaymentMethod.objects.select_for_update().filter(id__in=pm_ids).order_by('id')
    }
    if transfer.source_id and transfer.source_id in pms:
        pms[transfer.source_id].balance += transfer.amount
    if transfer.destination_id and transfer.destination_id in pms:
        pms[transfer.destination_id].balance -= transfer.amount
    for pm in pms.values():
        pm.save()

    transfer.delete()
    return JsonResponse({'status': 'ok'})

@require_POST
@login_required
def correct_balance(request, method_id):
    payment_method = get_object_or_404(PaymentMethod, id=method_id)

    # Gestione virgola nel backend se non gestita dal frontend o in fallback
    data = request.POST.copy()
    if 'new_balance' in data and ',' in str(data['new_balance']):
        data['new_balance'] = str(data['new_balance']).replace(',', '.')

    form = CorrectBalanceForm(data)
    if form.is_valid():
        payment_method.balance = form.cleaned_data['new_balance']
        payment_method.save()
        return JsonResponse({'status': 'ok'})

    # Restituisce JSON con errori per la gestione AJAX
    return JsonResponse({'status': 'error', 'errors': form.errors.as_json()}, status=400)

@login_required
def get_expense_details(request, expense_id):
    expense = get_object_or_404(Expense, id=expense_id)
    return JsonResponse(model_to_dict(expense)) 

@require_POST
@login_required
@transaction.atomic
def edit_expense(request, expense_id):
    expense = get_object_or_404(Expense, id=expense_id)
    old_amount = expense.amount
    old_payment_method = expense.payment_method

    form = ExpenseForm(request.POST, instance=expense)
    if form.is_valid():
        if old_payment_method and old_amount:
            old_pm = PaymentMethod.objects.select_for_update().get(id=old_payment_method.id)
            old_pm.balance += old_amount
            old_pm.save()

        updated_expense = form.save()

        if updated_expense.payment_method and updated_expense.amount:
            new_pm = PaymentMethod.objects.select_for_update().get(id=updated_expense.payment_method.id)
            new_pm.balance -= updated_expense.amount
            new_pm.save()

        return JsonResponse({'status': 'ok'})
    return JsonResponse({'status': 'error', 'errors': form.errors.as_json()}, status=400)


@require_POST
@login_required
@transaction.atomic
def delete_expense(request, expense_id):
    expense = get_object_or_404(Expense, id=expense_id)
    if expense.payment_method and expense.amount:
        pm = PaymentMethod.objects.select_for_update().get(id=expense.payment_method.id)
        pm.balance += expense.amount
        pm.save()
    expense.delete()
    return JsonResponse({'status': 'ok'})
