from decimal import Decimal
from django.contrib import messages
from django.core.cache import cache
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.http import JsonResponse
from django.views.decorators.http import require_POST
from django.contrib.auth.decorators import login_required
from django.utils import timezone
from django.forms.models import model_to_dict
from django.db.models import Sum, Count, Subquery, OuterRef, IntegerField, DecimalField, ExpressionWrapper, F, Value, Exists
from django.db.models.functions import Coalesce

from ..models import (
    Printer, Plate, Category, PaymentMethod, ExpenseCategory,
    MaintenanceLog, GlobalSetting, PrintFile, Filament, WorkOrder,
    Expense, StockItem, Spool, RawMaterial, get_global_setting
)
from ..forms import (
    PrinterForm, PlateForm, CategoryForm, PaymentMethodForm,
    ExpenseCategoryForm, MaintenanceLogForm, GeneralSettingsForm,
    NotificationSettingsForm
)
from ..utils import invalidate_navbar_badges_cache
from .notifications import get_notification_settings, generate_smart_alerts

@login_required
def settings_dashboard(request):
    year_filter = request.GET.get('year', '')

    electricity_cost_kwh = get_global_setting('electricity_cost_kwh', Decimal('0.25'))
    wear_tear_coeff = get_global_setting('wear_tear_coefficient', Decimal('0.10'))

    printers = Printer.objects.prefetch_related(
        'plates', 'maintenance_logs'
    ).annotate(
        plate_count=Count('plates', distinct=True),
        maintenance_count=Count('maintenance_logs', distinct=True),
    ).order_by('name')

    categories = Category.objects.annotate(project_count=Count('workorder')).order_by('name')

    # Subquery separate per evitare il prodotto cartesiano spese x vendite su PaymentMethod
    expense_count_sub = (
        Expense.objects.filter(payment_method=OuterRef('pk'))
        .values('payment_method')
        .annotate(c=Count('id'))
        .values('c')
    )
    sale_count_sub = (
        StockItem.objects.filter(payment_method=OuterRef('pk'))
        .values('payment_method')
        .annotate(c=Count('id'))
        .values('c')
    )
    payment_methods = PaymentMethod.objects.annotate(
        expense_count=Coalesce(Subquery(expense_count_sub, output_field=IntegerField()), 0),
        sale_count=Coalesce(Subquery(sale_count_sub, output_field=IntegerField()), 0),
    ).order_by('name')

    expense_categories = ExpenseCategory.objects.annotate(expense_count=Count('expense')).order_by('name')

    initial_data = {
        'electricity_cost': electricity_cost_kwh,
        'wear_tear_coefficient': wear_tear_coeff,
    }
    notif_cfg = get_notification_settings()
    notif_initial_data = {
        'notif_enable_notes': notif_cfg['enable_notes'],
        'notif_enable_orders': notif_cfg['enable_orders'],
        'notif_enable_spools': notif_cfg['enable_spools'],
        'notif_spool_threshold_g': notif_cfg['spool_threshold_g'],
        'notif_enable_raw_materials': notif_cfg['enable_raw_materials'],
        'notif_raw_materials_active_only': notif_cfg['raw_materials_active_only'],
    }

    context = {
        'printers': printers,
        'categories': categories,
        'payment_methods': payment_methods,
        'expense_categories': expense_categories,
        'printer_form': PrinterForm(),
        'plate_form': PlateForm(),
        'category_form': CategoryForm(),
        'payment_method_form': PaymentMethodForm(),
        'expense_category_form': ExpenseCategoryForm(),
        'maintenance_form': MaintenanceLogForm(),
        'general_settings_form': GeneralSettingsForm(initial=initial_data),
        'notification_settings_form': NotificationSettingsForm(initial=notif_initial_data),
        'page_title': 'Impostazioni',
        'available_years': [],
        'selected_year': int(year_filter) if year_filter.isdigit() else None,
    }
    return render(request, 'app_3dmage_management/settings.html', context)


@login_required
def documentation_dashboard(request):
    context = {
        'page_title': 'Documentazione',
        'electricity_cost_kwh': get_global_setting('electricity_cost_kwh', Decimal('0.25')),
        'wear_tear_coefficient': get_global_setting('wear_tear_coefficient', Decimal('0.10')),
    }
    return render(request, 'app_3dmage_management/documentation.html', context)



@require_POST
@login_required
def update_general_settings(request):
    form = GeneralSettingsForm(request.POST)
    if form.is_valid():
        GlobalSetting.objects.update_or_create(
            key='electricity_cost_kwh',
            defaults={'value': form.cleaned_data['electricity_cost']}
        )
        GlobalSetting.objects.update_or_create(
            key='wear_tear_coefficient',
            defaults={'value': form.cleaned_data['wear_tear_coefficient']}
        )
    return redirect('settings_dashboard')


@require_POST
@login_required
def update_notification_settings(request):
    form = NotificationSettingsForm(request.POST)
    if form.is_valid():
        bool_keys = [
            'notif_enable_notes',
            'notif_enable_orders',
            'notif_enable_spools',
            'notif_enable_raw_materials',
            'notif_raw_materials_active_only',
        ]
        for key in bool_keys:
            GlobalSetting.objects.update_or_create(
                key=key,
                defaults={'value': Decimal('1') if form.cleaned_data[key] else Decimal('0')}
            )
        GlobalSetting.objects.update_or_create(
            key='notif_spool_threshold_g',
            defaults={'value': Decimal(form.cleaned_data['notif_spool_threshold_g'])}
        )
        cache.delete('smart_alerts_last_run')
        generate_smart_alerts(force=True)
        invalidate_navbar_badges_cache()
        messages.success(request, "Impostazioni notifiche aggiornate.")
    return redirect(f"{reverse('settings_dashboard')}#notifications")


# --- Viste per AGGIUNGERE ---
@require_POST
@login_required
def add_printer(request):
    form = PrinterForm(request.POST)
    if form.is_valid(): form.save()
    return redirect('settings_dashboard')

@require_POST
@login_required
def add_plate(request):
    form = PlateForm(request.POST)
    if form.is_valid(): form.save()
    return redirect('settings_dashboard')

@require_POST
@login_required
def add_category(request):
    form = CategoryForm(request.POST)
    if form.is_valid(): form.save()
    return redirect('settings_dashboard')

@require_POST
@login_required
def add_payment_method(request):
    form = PaymentMethodForm(request.POST)
    if form.is_valid(): form.save()
    return redirect('settings_dashboard')

@require_POST
@login_required
def add_expense_category(request):
    form = ExpenseCategoryForm(request.POST)
    if form.is_valid(): form.save()
    return redirect('settings_dashboard')

# --- Viste per PRENDERE DETTAGLI (AJAX) ---
@login_required
def get_printer_details(request, pk):
    return JsonResponse(model_to_dict(get_object_or_404(Printer, pk=pk)))

@login_required
def get_plate_details(request, pk):
    return JsonResponse(model_to_dict(get_object_or_404(Plate, pk=pk)))

@login_required
def get_category_details(request, pk):
    return JsonResponse(model_to_dict(get_object_or_404(Category, pk=pk)))

@login_required
def get_payment_method_details(request, pk):
    return JsonResponse(model_to_dict(get_object_or_404(PaymentMethod, pk=pk)))

@login_required
def get_expense_category_details(request, pk):
    return JsonResponse(model_to_dict(get_object_or_404(ExpenseCategory, pk=pk)))

# --- Viste per MODIFICARE ---
@require_POST
@login_required
def edit_printer(request, pk):
    instance = get_object_or_404(Printer, pk=pk)
    form = PrinterForm(request.POST, instance=instance)
    if form.is_valid():
        form.save()
        return JsonResponse({'status': 'ok'})
    return JsonResponse({'status': 'error', 'errors': form.errors.as_json()}, status=400)

@require_POST
@login_required
def edit_plate(request, pk):
    instance = get_object_or_404(Plate, pk=pk)
    form = PlateForm(request.POST, instance=instance)
    if form.is_valid():
        form.save()
        return JsonResponse({'status': 'ok'})
    return JsonResponse({'status': 'error', 'errors': form.errors.as_json()}, status=400)

@require_POST
@login_required
def edit_category(request, pk):
    instance = get_object_or_404(Category, pk=pk)
    form = CategoryForm(request.POST, instance=instance)
    if form.is_valid():
        form.save()
        return JsonResponse({'status': 'ok'})
    return JsonResponse({'status': 'error', 'errors': form.errors.as_json()}, status=400)

@require_POST
@login_required
def edit_payment_method(request, pk):
    instance = get_object_or_404(PaymentMethod, pk=pk)
    form = PaymentMethodForm(request.POST, instance=instance)
    if form.is_valid():
        form.save()
        return JsonResponse({'status': 'ok'})
    return JsonResponse({'status': 'error', 'errors': form.errors.as_json()}, status=400)

@require_POST
@login_required
def edit_expense_category(request, pk):
    instance = get_object_or_404(ExpenseCategory, pk=pk)
    form = ExpenseCategoryForm(request.POST, instance=instance)
    if form.is_valid():
        form.save()
        return JsonResponse({'status': 'ok'})
    return JsonResponse({'status': 'error', 'errors': form.errors.as_json()}, status=400)

# --- Viste per ELIMINARE ---
@require_POST
@login_required
def delete_printer(request, pk):
    instance = get_object_or_404(Printer, pk=pk)
    if instance.print_files.exists():
        return JsonResponse({'status': 'error', 'message': 'Impossibile eliminare: stampante usata in uno o più file di stampa.'}, status=400)
    if instance.plates.exists():
        return JsonResponse({'status': 'error', 'message': 'Impossibile eliminare: prima elimina i piatti associati.'}, status=400)
    instance.delete()
    return JsonResponse({'status': 'ok'})

@require_POST
@login_required
def delete_plate(request, pk):
    instance = get_object_or_404(Plate, pk=pk)
    if instance.printfile_set.exists():
        return JsonResponse({'status': 'error', 'message': 'Impossibile eliminare: piatto usato in uno o più file di stampa.'}, status=400)
    instance.delete()
    return JsonResponse({'status': 'ok'})

@require_POST
@login_required
def delete_category(request, pk):
    instance = get_object_or_404(Category, pk=pk)
    if instance.project_set.exists():
        return JsonResponse({'status': 'error', 'message': 'Impossibile eliminare: categoria usata in uno o più progetti.'}, status=400)
    instance.delete()
    return JsonResponse({'status': 'ok'})

@require_POST
@login_required
def delete_payment_method(request, pk):
    instance = get_object_or_404(PaymentMethod, pk=pk)
    if (
        instance.expense_set.exists()
        or instance.stockitem_set.exists()
        or instance.outgoing_transfers.exists()
        or instance.incoming_transfers.exists()
    ):
        return JsonResponse({'status': 'error', 'message': 'Metodo in uso in spese, vendite o trasferimenti, impossibile eliminare.'}, status=400)
    instance.delete()
    return JsonResponse({'status': 'ok'})

@require_POST
@login_required
def delete_expense_category(request, pk):
    instance = get_object_or_404(ExpenseCategory, pk=pk)
    if instance.expense_set.exists():
        return JsonResponse({'status': 'error', 'message': 'Categoria in uso in una o più spese, impossibile eliminare.'}, status=400)
    instance.delete()
    return JsonResponse({'status': 'ok'})



@require_POST
@login_required
def add_maintenance_log(request):
    form = MaintenanceLogForm(request.POST)
    if form.is_valid():
        form.save()
    return redirect('settings_dashboard')


@login_required
def api_get_costs(request):
    cost_kwh = get_global_setting('electricity_cost_kwh', Decimal('0.25'))

    weight_sub = (
        Spool.objects.filter(filament=OuterRef('pk'))
        .values('filament')
        .annotate(total=Sum('initial_weight_g'))
        .values('total')
    )
    cost_sub = (
        Spool.objects.filter(filament=OuterRef('pk'))
        .values('filament')
        .annotate(total=Sum('cost'))
        .values('total')
    )

    has_positive_active_spool = Exists(
        Spool.objects.filter(filament=OuterRef('pk'), is_active=True)
        .with_weights()
        .filter(annotated_remaining_weight__gt=0)
    )

    filaments = (
        Filament.objects.annotate(has_usable_spool=has_positive_active_spool)
        .filter(has_usable_spool=True)
        .annotate(
            total_spool_weight=Coalesce(Subquery(weight_sub, output_field=IntegerField()), 0),
            total_spool_cost=Coalesce(
                Subquery(cost_sub, output_field=DecimalField(max_digits=12, decimal_places=2)),
                Decimal('0.00'),
            ),
        )
        .order_by('material', 'color_code')
    )

    filaments_data = []
    for f in filaments:
        cost_per_gram = (
            (f.total_spool_cost / Decimal(f.total_spool_weight))
            if f.total_spool_weight > 0
            else Decimal('0.00')
        )
        filaments_data.append({
            'id': f.id,
            'name': str(f),
            'cost_per_gram': float(cost_per_gram),
            'color_hex': f.color_hex,
            'color_name': f.color_name or '',
            'material': f.material,
            'color_code': f.color_code,
            'brand': f.brand,
        })

    printers_data = [
        {
            'id': p.id,
            'name': p.name,
            'model': p.model or '',
            'power_consumption': p.power_consumption,
            'tag': p.tag or '',
        }
        for p in Printer.objects.all().order_by('name')
    ]

    raw_materials_data = [
        {
            'id': rm.id,
            'name': rm.name,
            'average_unit_cost': float(rm.average_unit_cost),
            'available_quantity': int(rm.available_quantity),
        }
        for rm in RawMaterial.objects.with_stock_info().order_by('name')
    ]

    return JsonResponse({
        'electricity_cost_kwh': float(cost_kwh),
        'filaments': filaments_data,
        'printers': printers_data,
        'raw_materials': raw_materials_data,
    })
