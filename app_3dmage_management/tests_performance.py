import datetime
import json
import tarfile
import tempfile
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.management import call_command
from django.db import connection
from django.db.models import Sum
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from .models import (
    Category,
    Expense,
    ExpenseCategory,
    Filament,
    FilamentUsage,
    GlobalSetting,
    MasterFilamentUsage,
    MasterPrintFile,
    Note,
    Notification,
    PaymentMethod,
    Plate,
    Printer,
    PrintFile,
    Project,
    ProjectOutput,
    ProjectPart,
    RawMaterial,
    RawMaterialPurchase,
    Spool,
    StockItem,
    Transfer,
    WorkOrder,
    WorkOrderRawMaterial,
    get_app_version,
    get_global_setting,
)
from .views.notifications import generate_smart_alerts


class PerformanceAndOptimizationTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(username='perfuser', password='password123')
        self.client.force_login(self.user)

        self.category = Category.objects.create(name='Gadget')
        self.printer1 = Printer.objects.create(name='Bambu A1', model='A1', power_consumption=120, tag='A1')
        self.printer2 = Printer.objects.create(name='Prusa MK4', model='MK4', power_consumption=150, tag='MK')
        self.plate1 = Plate.objects.create(name='Textured PEI', printer=self.printer1)

        self.filament_pla = Filament.objects.create(
            material='PLA', color_code='101', brand='Bambu', color_hex='#FF5500', color_name='Arancione'
        )
        self.filament_petg = Filament.objects.create(
            material='PETG', color_code='202', brand='Sunlu', color_hex='#0055FF', color_name='Blu'
        )
        self.spool_pla = Spool.objects.create(
            filament=self.filament_pla, initial_weight_g=1000, cost=Decimal('20.00'), identifier='A', is_active=True
        )
        self.spool_petg = Spool.objects.create(
            filament=self.filament_petg, initial_weight_g=1000, cost=Decimal('25.00'), identifier='A', is_active=True
        )

    def test_sqlite_safe_pragmas_and_global_setting_cache(self):
        if connection.vendor == 'sqlite':
            with connection.cursor() as cursor:
                cursor.execute('PRAGMA temp_store;')
                self.assertEqual(cursor.fetchone()[0], 2)  # MEMORY

        GlobalSetting.objects.create(key='electricity_cost_kwh', value=Decimal('0.3000'))
        # First call populates cache
        val1 = get_global_setting('electricity_cost_kwh', Decimal('0.25'))
        self.assertEqual(val1, Decimal('0.3000'))

        # Second call hits cache with 0 DB queries
        with CaptureQueriesContext(connection) as ctx:
            val2 = get_global_setting('electricity_cost_kwh', Decimal('0.25'))
        self.assertEqual(val2, Decimal('0.3000'))
        self.assertEqual(len(ctx), 0)

        # Updating setting invalidates cache automatically
        gs = GlobalSetting.objects.get(key='electricity_cost_kwh')
        gs.value = Decimal('0.4000')
        gs.save()
        self.assertEqual(get_global_setting('electricity_cost_kwh', Decimal('0.25')), Decimal('0.4000'))

    def test_active_dashboard_query_count_and_htmx_204(self):
        for i in range(15):
            wo = WorkOrder.objects.create(
                name=f'Active Order {i}',
                category=self.category,
                status=WorkOrder.Status.TODO if i % 2 == 0 else WorkOrder.Status.PRINTING,
                priority=WorkOrder.Priority.HIGH,
            )
            PrintFile.objects.create(work_order=wo, name=f'pf_{i}_a', status=PrintFile.Status.TODO, print_time_seconds=1800, printer=self.printer1)
            PrintFile.objects.create(work_order=wo, name=f'pf_{i}_b', status=PrintFile.Status.DONE, print_time_seconds=3600, printer=self.printer1)

        with CaptureQueriesContext(connection) as ctx:
            res = self.client.get(reverse('project_dashboard'))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(res.context['active_projects']), 15)
        # Bound avoids N+1 (15 orders * 8 queries would be ~120+ queries)
        self.assertLessEqual(len(ctx), 14)

        # HTMX matching version returns 204 with minimal queries
        server_v = res.context['server_version']
        with CaptureQueriesContext(connection) as ctx_204:
            res_204 = self.client.get(
                reverse('project_dashboard') + f'?view=active&v={server_v}',
                HTTP_HX_REQUEST='true',
            )
        self.assertEqual(res_204.status_code, 204)
        self.assertLessEqual(len(ctx_204), 4)

        # HTMX stale version renders partial table cleanly
        res_partial = self.client.get(
            reverse('project_dashboard') + '?view=active&v=outdated',
            HTTP_HX_REQUEST='true',
        )
        self.assertEqual(res_partial.status_code, 200)
        self.assertTemplateUsed(res_partial, 'app_3dmage_management/partials/work_order_table_active.html')

    def test_completed_dashboard_paginates_before_prefetch_and_sorts(self):
        now = timezone.now()
        for i in range(35):
            wo = WorkOrder.objects.create(
                name=f'Done Order {i:02d}',
                category=self.category,
                status=WorkOrder.Status.DONE,
                completed_at=now - datetime.timedelta(days=i),
            )
            pf = PrintFile.objects.create(
                work_order=wo, name=f'done_pf_{i}', status=PrintFile.Status.DONE,
                print_time_seconds=600 * (i + 1), printer=self.printer1
            )
            FilamentUsage.objects.create(print_file=pf, spool=self.spool_pla, grams_used=Decimal('10.00') + i)

        with CaptureQueriesContext(connection) as ctx:
            res = self.client.get(reverse('project_dashboard') + '?view=completed')
        self.assertEqual(res.status_code, 200)
        page_obj = res.context['completed_projects']
        self.assertEqual(len(page_obj), 25)
        self.assertEqual(page_obj.paginator.count, 35)
        self.assertLessEqual(len(ctx), 18)

        # Sorting by annotated field works
        res_sorted = self.client.get(
            reverse('project_dashboard') + '?view=completed&sort_completed=total_grams_used&order_completed=desc'
        )
        self.assertEqual(res_sorted.status_code, 200)
        sorted_items = list(res_sorted.context['completed_projects'])
        self.assertEqual(len(sorted_items), 25)
        self.assertGreaterEqual(sorted_items[0].total_grams_used, sorted_items[-1].total_grams_used)

    def test_kanban_and_gantt_bounded_queries(self):
        for i in range(10):
            wo = WorkOrder.objects.create(
                name=f'Board Order {i}',
                status=WorkOrder.Status.TODO if i % 2 == 0 else WorkOrder.Status.PRINTING,
            )
            PrintFile.objects.create(work_order=wo, name=f'f_{i}', status=PrintFile.Status.TODO, print_time_seconds=900)

        with CaptureQueriesContext(connection) as ctx_kanban:
            res_k = self.client.get(reverse('project_kanban_board'))
        self.assertEqual(res_k.status_code, 200)
        self.assertLessEqual(len(ctx_kanban), 10)

        with CaptureQueriesContext(connection) as ctx_gantt:
            res_g = self.client.get(reverse('project_gantt_board'))
        self.assertEqual(res_g.status_code, 200)
        self.assertLessEqual(len(ctx_gantt), 8)

    def test_project_detail_eliminates_n_plus_one(self):
        master = Project.objects.create(name='Multi-Part Master', category=self.category)
        part1 = ProjectPart.objects.create(project=master, name='Body', pieces_per_item=1, order=1)
        part2 = ProjectPart.objects.create(project=master, name='Cap', pieces_per_item=2, order=2)

        mat = RawMaterial.objects.create(name='Vite M3')
        RawMaterialPurchase.objects.create(raw_material=mat, quantity=100, cost=Decimal('10.00'))

        wo = WorkOrder.objects.create(name='Detail WO', project=master, category=self.category, quantity=2)
        WorkOrderRawMaterial.objects.create(work_order=wo, raw_material=mat, quantity=4)

        for i in range(10):
            pf = PrintFile.objects.create(
                work_order=wo,
                project_part=part1 if i % 2 == 0 else part2,
                name=f'part_file_{i}',
                printer=self.printer1,
                plate=self.plate1,
                print_time_seconds=1800,
                status=PrintFile.Status.DONE,
                produced_quantity=1,
                actual_quantity=1,
            )
            FilamentUsage.objects.create(print_file=pf, spool=self.spool_pla, grams_used=Decimal('25.00'))

        # Warm GlobalSetting cache first, then measure steady-state detail load
        get_global_setting('electricity_cost_kwh', Decimal('0.25'))
        get_global_setting('wear_tear_coefficient', Decimal('0.10'))

        with CaptureQueriesContext(connection) as ctx:
            res = self.client.get(reverse('project_detail', args=[wo.id]))
        self.assertEqual(res.status_code, 200)
        self.assertLessEqual(len(ctx), 20)
        self.assertEqual(res.context['completed_items_count'], 2)
        self.assertGreater(res.context['total_project_cost'], Decimal('0.00'))

        # Adding 10 more print files must NOT increase query count (proves O(1) no N+1)
        for i in range(10, 20):
            pf = PrintFile.objects.create(
                work_order=wo,
                project_part=part1 if i % 2 == 0 else part2,
                name=f'part_file_{i}',
                printer=self.printer1,
                plate=self.plate1,
                print_time_seconds=1800,
                status=PrintFile.Status.DONE,
                produced_quantity=1,
                actual_quantity=1,
            )
            FilamentUsage.objects.create(print_file=pf, spool=self.spool_pla, grams_used=Decimal('25.00'))

        with CaptureQueriesContext(connection) as ctx_more:
            res_more = self.client.get(reverse('project_detail', args=[wo.id]))
        self.assertEqual(res_more.status_code, 200)
        self.assertLessEqual(len(ctx_more), 18)

    def test_projects_library_and_master_detail_pagination_and_queries(self):
        for i in range(30):
            proj = Project.objects.create(name=f'Master {i:02d}', category=self.category)
            part = ProjectPart.objects.create(project=proj, name='Main', order=1)
            ProjectOutput.objects.create(project=proj, name=f'Out {i}', quantity=1)
            mpf = MasterPrintFile.objects.create(
                project=proj, name=f'gcode_{i}', printer=self.printer1, plate=self.plate1, estimated_time_seconds=1200
            )
            mpf.project_parts.add(part)
            MasterFilamentUsage.objects.create(master_print_file=mpf, filament=self.filament_pla, grams_used=Decimal('15.00'))

        with CaptureQueriesContext(connection) as ctx_lib:
            res_lib = self.client.get(reverse('projects_library'))
        self.assertEqual(res_lib.status_code, 200)
        self.assertEqual(len(res_lib.context['projects']), 24)
        self.assertEqual(res_lib.context['projects'].paginator.count, 30)
        self.assertLessEqual(len(ctx_lib), 15)

        target_proj = Project.objects.first()
        with CaptureQueriesContext(connection) as ctx_det:
            res_det = self.client.get(reverse('project_master_detail', args=[target_proj.id]))
        self.assertEqual(res_det.status_code, 200)
        self.assertLessEqual(len(ctx_det), 16)

    def test_print_queue_board_no_first_n_plus_one(self):
        wo = WorkOrder.objects.create(name='Queue WO', status=WorkOrder.Status.TODO)
        for i in range(10):
            printer = self.printer1 if i % 2 == 0 else self.printer2
            pf = PrintFile.objects.create(
                work_order=wo,
                name=f'queue_file_{i}',
                printer=printer,
                plate=self.plate1 if printer == self.printer1 else None,
                status=PrintFile.Status.PRINTING if i < 2 else PrintFile.Status.TODO,
                queue_position=i,
                print_time_seconds=1800,
            )
            FilamentUsage.objects.create(print_file=pf, spool=self.spool_pla, grams_used=Decimal('12.00'))

        with CaptureQueriesContext(connection) as ctx:
            res = self.client.get(reverse('print_queue_board'))
        self.assertEqual(res.status_code, 200)
        self.assertLessEqual(len(ctx), 12)
        html = res.content.decode('utf-8')
        self.assertIn('data-sort-material="pla-101-bambu"', html)

    def test_inventory_dashboard_pagination_sort_and_htmx(self):
        wo = WorkOrder.objects.create(name='Stock WO')
        for i in range(60):
            StockItem.objects.create(
                work_order=wo,
                custom_id=f'26{i:03d}',
                name=f'Widget {i:02d}',
                quantity=2,
                material_cost=Decimal('3.00') + i,
                labor_cost=Decimal('1.00'),
                suggested_price=Decimal('15.00'),
                status=StockItem.Status.IN_STOCK,
            )

        with CaptureQueriesContext(connection) as ctx:
            res = self.client.get(reverse('inventory_dashboard') + '?sort=total_cost&order=desc')
        self.assertEqual(res.status_code, 200)
        page_obj = res.context['stock_items']
        self.assertEqual(len(page_obj), 50)
        self.assertEqual(page_obj.paginator.count, 60)
        self.assertGreater(page_obj[0].annotated_total_cost, page_obj[-1].annotated_total_cost)
        self.assertLessEqual(len(ctx), 10)

        server_v = res.context['server_version']
        res_204 = self.client.get(reverse('inventory_dashboard') + f'?v={server_v}', HTTP_HX_REQUEST='true')
        self.assertEqual(res_204.status_code, 204)

    def test_filament_apis_query_bounds_and_math(self):
        wo = WorkOrder.objects.create(name='Spool Test WO', status=WorkOrder.Status.TODO)
        pf_done = PrintFile.objects.create(work_order=wo, name='Done', status=PrintFile.Status.DONE)
        pf_todo = PrintFile.objects.create(work_order=wo, name='Todo', status=PrintFile.Status.TODO)
        FilamentUsage.objects.create(print_file=pf_done, spool=self.spool_pla, grams_used=Decimal('250.00'))
        FilamentUsage.objects.create(print_file=pf_todo, spool=self.spool_pla, grams_used=Decimal('150.00'))

        with CaptureQueriesContext(connection) as ctx_spools:
            res_spools = self.client.get(reverse('api_get_filament_spools', args=[self.filament_pla.id]))
        self.assertEqual(res_spools.status_code, 200)
        self.assertLessEqual(len(ctx_spools), 6)
        payload = res_spools.json()
        self.assertEqual(payload['active_spools'][0]['remaining'], 750.0)
        self.assertEqual(payload['active_spools'][0]['available'], 600.0)
        self.assertEqual(payload['filament_available'], 600.0)

        with CaptureQueriesContext(connection) as ctx_costs:
            res_costs = self.client.get(reverse('api_get_costs'))
        self.assertEqual(res_costs.status_code, 200)
        self.assertLessEqual(len(ctx_costs), 9)
        self.assertIn('raw_materials', res_costs.json())
        pla_cost = next(f for f in res_costs.json()['filaments'] if f['id'] == self.filament_pla.id)
        self.assertAlmostEqual(pla_cost['cost_per_gram'], 0.02, places=4)

    def test_settings_payment_method_counts_no_cartesian_product(self):
        pm = PaymentMethod.objects.create(name='Satispay', balance=Decimal('100.00'))
        exp_cat = ExpenseCategory.objects.create(name='Varie')
        for i in range(3):
            Expense.objects.create(description=f'Exp {i}', amount=Decimal('5.00'), category=exp_cat, payment_method=pm)
        for i in range(4):
            StockItem.objects.create(name=f'Sale {i}', quantity=1, status=StockItem.Status.SOLD, sale_price=Decimal('10.00'), payment_method=pm)

        res = self.client.get(reverse('settings_dashboard'))
        self.assertEqual(res.status_code, 200)
        pm_annotated = next(m for m in res.context['payment_methods'] if m.id == pm.id)
        self.assertEqual(pm_annotated.expense_count, 3)
        self.assertEqual(pm_annotated.sale_count, 4)

    def test_lock_and_unlock_do_not_bump_global_version(self):
        wo = WorkOrder.objects.create(name='Lock Test')
        v_before = get_app_version()

        res_lock = self.client.post(reverse('lock_item', args=['project', wo.id]))
        self.assertEqual(res_lock.status_code, 200)
        self.assertEqual(get_app_version(), v_before)

        wo.refresh_from_db()
        self.assertEqual(wo.locked_by, self.user)

        res_unlock = self.client.post(reverse('unlock_item', args=['project', wo.id]))
        self.assertEqual(res_unlock.status_code, 200)
        self.assertEqual(get_app_version(), v_before)

        wo.refresh_from_db()
        self.assertIsNone(wo.locked_by)

    @override_settings(SMART_ALERTS_COOLDOWN_SECONDS=600)
    def test_generate_smart_alerts_cooldown_and_low_raw_material(self):
        low_mat = RawMaterial.objects.create(name='Calamite Esaurite')
        RawMaterialPurchase.objects.create(raw_material=low_mat, quantity=5, cost=Decimal('5.00'))
        wo = WorkOrder.objects.create(name='Consuma tutto', status=WorkOrder.Status.TODO)
        WorkOrderRawMaterial.objects.create(work_order=wo, raw_material=low_mat, quantity=5)

        low_spool = Spool.objects.create(
            filament=self.filament_pla, initial_weight_g=100, cost=Decimal('2.00'), identifier='B', is_active=True
        )

        cache.clear()
        generate_smart_alerts()
        messages_created = list(Notification.objects.values_list('message', flat=True))
        self.assertTrue(any('Calamite Esaurite' in m for m in messages_created))
        self.assertTrue(any(f'Bobina #{low_spool.id}' in m for m in messages_created))

        # Second call during cooldown should skip without querying/creating new notifications
        Note.objects.create(
            title='Nota urgente test',
            due_date=timezone.now().date() - datetime.timedelta(days=1),
            is_completed=False,
        )
        with CaptureQueriesContext(connection) as ctx:
            generate_smart_alerts()
        self.assertEqual(len(ctx), 0)
        self.assertFalse(Notification.objects.filter(message__icontains='Nota urgente test').exists())

    def test_sales_and_accounting_year_default_and_pagination_totals(self):
        today = timezone.now().date()
        current_year = today.year
        prev_year_date = datetime.date(current_year - 1, 6, 15)
        pm = PaymentMethod.objects.create(name='Contanti', balance=Decimal('500.00'))

        # 55 sales in current year (10€ each -> 550€ total)
        for i in range(55):
            StockItem.objects.create(
                name=f'Item Curr {i:02d}',
                quantity=1,
                material_cost=Decimal('2.00'),
                labor_cost=Decimal('1.00'),
                sale_price=Decimal('10.00'),
                payment_method=pm,
                sold_at=today,
                status=StockItem.Status.SOLD,
            )
        # 2 sales in previous year (100€ each)
        for i in range(2):
            StockItem.objects.create(
                name=f'Item Old {i}',
                quantity=1,
                material_cost=Decimal('10.00'),
                sale_price=Decimal('100.00'),
                payment_method=pm,
                sold_at=prev_year_date,
                status=StockItem.Status.SOLD,
            )

        # Expenses: 5 in current year (20€ each = 100€), 1 in previous year (300€)
        for i in range(5):
            Expense.objects.create(description=f'Exp Curr {i}', amount=Decimal('20.00'), expense_date=today, payment_method=pm)
        Expense.objects.create(description='Exp Old', amount=Decimal('300.00'), expense_date=prev_year_date, payment_method=pm)

        # Sales default -> current year only, paginated at 50, total covers all 55 (550€)
        res_sales = self.client.get(reverse('sales_dashboard'))
        self.assertEqual(res_sales.status_code, 200)
        self.assertEqual(len(res_sales.context['sold_items']), 50)
        self.assertEqual(res_sales.context['sold_items'].paginator.count, 55)
        self.assertEqual(res_sales.context['total_sales'], Decimal('550.00'))

        # Sales ?year=all -> includes previous year (57 items, 750€)
        res_sales_all = self.client.get(reverse('sales_dashboard') + '?year=all')
        self.assertEqual(res_sales_all.status_code, 200)
        self.assertEqual(res_sales_all.context['sold_items'].paginator.count, 57)
        self.assertEqual(res_sales_all.context['total_sales'], Decimal('750.00'))

        # Accounting default -> tab 'all', current year, paginated at 50 (income 550, expenses 100, profit 450)
        res_acc = self.client.get(reverse('accounting_dashboard'))
        self.assertEqual(res_acc.status_code, 200)
        self.assertEqual(res_acc.context['active_tab'], 'all')
        self.assertIsNone(res_acc.context['income_items'])
        self.assertEqual(len(res_acc.context['all_movements']), 50)
        self.assertEqual(res_acc.context['all_movements'].paginator.count, 60)
        self.assertEqual(res_acc.context['total_income'], Decimal('550.00'))
        self.assertEqual(res_acc.context['total_expenses'], Decimal('100.00'))
        self.assertEqual(res_acc.context['profit'], Decimal('450.00'))

        # Page 2 of 'all' tab returns remaining 10 movements
        res_acc_p2 = self.client.get(reverse('accounting_dashboard') + '?all_page=2')
        self.assertEqual(res_acc_p2.status_code, 200)
        self.assertEqual(len(res_acc_p2.context['all_movements']), 10)
        self.assertEqual(res_acc_p2.context['all_movements'].number, 2)

        # ?tab=income paginates income items at 50
        res_acc_inc = self.client.get(reverse('accounting_dashboard') + '?tab=income')
        self.assertEqual(res_acc_inc.status_code, 200)
        self.assertEqual(res_acc_inc.context['active_tab'], 'income')
        self.assertEqual(len(res_acc_inc.context['income_items']), 50)
        self.assertIsNone(res_acc_inc.context['all_movements'])

        # Accounting ?year=all -> income 750, expenses 400, profit 350
        res_acc_all = self.client.get(reverse('accounting_dashboard') + '?year=all')
        self.assertEqual(res_acc_all.status_code, 200)
        self.assertEqual(res_acc_all.context['total_income'], Decimal('750.00'))
        self.assertEqual(res_acc_all.context['total_expenses'], Decimal('400.00'))
        self.assertEqual(res_acc_all.context['profit'], Decimal('350.00'))

    def test_statistics_sql_aggregation_matches_exact_calculations(self):
        GlobalSetting.objects.update_or_create(key='electricity_cost_kwh', defaults={'value': Decimal('0.2500')})
        GlobalSetting.objects.update_or_create(key='wear_tear_coefficient', defaults={'value': Decimal('0.1000')})

        now = timezone.now()
        last_year_dt = now - datetime.timedelta(days=370)
        wo = WorkOrder.objects.create(name='Stats WO')

        # 1h print on printer1 (120W), DONE, 100g PLA (20€/1000g = 2.00€)
        # elec = 0.12 kWh * 0.25 = 0.03€, wear = 1h * 0.10 = 0.10€
        pf1 = PrintFile.objects.create(
            work_order=wo, name='S1', printer=self.printer1, status=PrintFile.Status.DONE,
            print_time_seconds=3600, created_at=now
        )
        FilamentUsage.objects.create(print_file=pf1, spool=self.spool_pla, grams_used=Decimal('100.00'))

        # 2h print on printer2 (150W), FAILED, 200g PETG (25€/1000g = 5.00€)
        # elec = 0.30 kWh * 0.25 = 0.075€, wear = 2h * 0.10 = 0.20€
        pf2 = PrintFile.objects.create(
            work_order=wo, name='S2', printer=self.printer2, status=PrintFile.Status.FAILED,
            print_time_seconds=7200, created_at=now
        )
        FilamentUsage.objects.create(print_file=pf2, spool=self.spool_petg, grams_used=Decimal('200.00'))

        # Old year print (should be excluded by default current-year filter)
        pf_old = PrintFile.objects.create(
            work_order=wo, name='Old', printer=self.printer1, status=PrintFile.Status.DONE,
            print_time_seconds=3600, created_at=last_year_dt
        )
        FilamentUsage.objects.create(print_file=pf_old, spool=self.spool_pla, grams_used=Decimal('500.00'))

        res = self.client.get(reverse('statistics_dashboard'))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.context['total_prints'], 2)
        self.assertEqual(res.context['successful_prints'], 1)
        self.assertEqual(res.context['failed_prints'], 1)
        self.assertEqual(res.context['total_time_formatted'], '1 ore 0 min')
        self.assertEqual(res.context['total_kg'], 0.3)
        self.assertEqual(res.context['total_material_cost'], Decimal('7.00'))
        self.assertEqual(res.context['total_electricity_cost'], Decimal('0.10'))  # round(0.03 + 0.075, 2) = 0.10 (half-to-even)
        self.assertEqual(res.context['total_wear_tear_cost'], Decimal('0.30'))
        self.assertEqual(res.context['total_cost'], Decimal('7.40'))

        # ?year=all includes the old year print too
        res_all = self.client.get(reverse('statistics_dashboard') + '?year=all')
        self.assertEqual(res_all.status_code, 200)
        self.assertEqual(res_all.context['total_prints'], 3)
        self.assertEqual(res_all.context['total_kg'], 0.8)

    def test_backup_app_mysql_branch(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            def fake_run(cmd, stdout=None, stderr=None, env=None):
                stdout.write(b'-- MySQL dump test\n')
                class Res:
                    returncode = 0
                return Res()

            mysql_cfg = {
                'ENGINE': 'django.db.backends.mysql',
                'NAME': 'myuser$3dmage',
                'USER': 'myuser',
                'PASSWORD': 'mysql-secret-password',
                'HOST': 'myuser.mysql.pythonanywhere-services.com',
                'PORT': '3306',
            }
            with patch.dict(settings.DATABASES['default'], mysql_cfg, clear=True):
                with patch('app_3dmage_management.management.commands.backup_app.subprocess.run', side_effect=fake_run) as mock_run:
                    call_command('backup_app', dest=tmpdir, keep=5)

            mock_run.assert_called_once()
            cmd_called = mock_run.call_args.args[0]
            env_passed = mock_run.call_args.kwargs['env']
            self.assertEqual(cmd_called[0], 'mysqldump')
            self.assertIn('--single-transaction', cmd_called)
            self.assertIn('--no-tablespaces', cmd_called)
            self.assertIn('--set-gtid-purged=OFF', cmd_called)
            self.assertIn('--column-statistics=0', cmd_called)
            self.assertNotIn('--routines', cmd_called)
            self.assertIn('myuser$3dmage', cmd_called)
            self.assertEqual(env_passed['MYSQL_PWD'], 'mysql-secret-password')

            archives = list(Path(tmpdir).glob('3dmage_backup_*.tar.gz'))
            self.assertEqual(len(archives), 1)
            with tarfile.open(archives[0], 'r:gz') as tar:
                names = tar.getnames()
            self.assertIn('db_backup.sql', names)

        # Fallback retry when older mysqldump rejects --column-statistics=0 / --set-gtid-purged=OFF
        with tempfile.TemporaryDirectory() as tmpdir2:
            calls = []

            def fake_run_fallback(cmd, stdout=None, stderr=None, env=None):
                calls.append(cmd)
                class Res:
                    pass
                res = Res()
                if '--column-statistics=0' in cmd:
                    res.returncode = 2
                    res.stderr = b"mysqldump: unknown variable 'column-statistics=0'\n"
                else:
                    stdout.write(b'-- MySQL fallback dump\n')
                    res.returncode = 0
                    res.stderr = b''
                return res

            mysql_cfg = {
                'ENGINE': 'django.db.backends.mysql',
                'NAME': 'myuser$3dmage',
                'USER': 'myuser',
                'PASSWORD': 'mysql-secret-password',
                'HOST': 'myuser.mysql.pythonanywhere-services.com',
                'PORT': '3306',
            }
            with patch.dict(settings.DATABASES['default'], mysql_cfg, clear=True):
                with patch('app_3dmage_management.management.commands.backup_app.subprocess.run', side_effect=fake_run_fallback):
                    call_command('backup_app', dest=tmpdir2, keep=5)

            self.assertEqual(len(calls), 2)
            self.assertNotIn('--column-statistics=0', calls[1])
            self.assertIn('--no-tablespaces', calls[1])

    def test_with_net_values_matches_python_fee_rounding(self):
        satispay = PaymentMethod.objects.create(name='Satispay Business')
        sumup = PaymentMethod.objects.create(name='SumUp')

        s1 = StockItem.objects.create(
            name='Satispay 10',
            quantity=1,
            material_cost=Decimal('2.00'),
            labor_cost=Decimal('1.00'),
            sale_price=Decimal('10.00'),
            payment_method=satispay,
            sold_at=datetime.date(2026, 11, 30),
            status=StockItem.Status.SOLD,
        )
        s2 = StockItem.objects.create(
            name='Satispay under 10',
            quantity=1,
            material_cost=Decimal('1.50'),
            sale_price=Decimal('9.99'),
            payment_method=satispay,
            sold_at=datetime.date(2026, 11, 30),
            status=StockItem.Status.SOLD,
        )
        s3 = StockItem.objects.create(
            name='Satispay 30',
            quantity=3,
            material_cost=Decimal('6.00'),
            sale_price=Decimal('10.00'),
            payment_method=satispay,
            sold_at=datetime.date(2026, 11, 30),
            status=StockItem.Status.SOLD,
        )
        s4 = StockItem.objects.create(
            name='Satispay storico',
            quantity=1,
            material_cost=Decimal('2.00'),
            sale_price=Decimal('10.00'),
            payment_method=satispay,
            sold_at=datetime.date(2026, 9, 3),
            status=StockItem.Status.SOLD,
        )
        s5 = StockItem.objects.create(
            name='SumUp 10',
            quantity=1,
            material_cost=Decimal('2.00'),
            sale_price=Decimal('10.00'),
            payment_method=sumup,
            sold_at=datetime.date(2026, 11, 30),
            status=StockItem.Status.SOLD,
        )

        annotated = list(StockItem.objects.filter(id__in=[s1.id, s2.id, s3.id, s4.id, s5.id]).with_net_values())
        for item in annotated:
            self.assertEqual(item.annotated_net_revenue, item.get_net_revenue(), msg=item.name)
            self.assertEqual(item.annotated_net_profit, item.get_net_profit(), msg=item.name)

        sql_total = StockItem.objects.filter(id__in=[s1.id, s2.id, s3.id, s4.id, s5.id]).with_net_values().aggregate(
            total=Sum('annotated_net_revenue')
        )['total']
        py_total = sum((i.get_net_revenue() for i in annotated), Decimal('0.00'))
        self.assertEqual(sql_total, py_total)

        def max_parens_depth(sql):
            depth = peak = 0
            for ch in sql:
                if ch == '(':
                    depth += 1
                    if depth > peak:
                        peak = depth
                elif ch == ')':
                    depth -= 1
            return peak

        self.client.force_login(self.user)
        for url in (
            '/sales/',
            '/sales/?year=all',
            '/sales/?sort=annotated_net_profit&order=desc',
            '/accounting/',
        ):
            with CaptureQueriesContext(connection) as ctx:
                response = self.client.get(url)
            self.assertEqual(response.status_code, 200, msg=url)
            for query in ctx:
                self.assertLessEqual(max_parens_depth(query['sql']), 23, msg=f'{url}: {query["sql"][:160]}')
                self.assertLessEqual(len(query['sql']), 7500, msg=f'{url}: len={len(query["sql"])}')

    def test_template_order_creation_caches_spools_and_distributes_sequentially(self):
        # Empty self.spool_pla down to 120g available so first 80g fits on A, next 80g picks B
        seed_wo = WorkOrder.objects.create(name='Seed WO', status=WorkOrder.Status.DONE)
        seed_pf = PrintFile.objects.create(work_order=seed_wo, name='Seed', status=PrintFile.Status.DONE)
        FilamentUsage.objects.create(print_file=seed_pf, spool=self.spool_pla, grams_used=Decimal('880.00'))
        spool_b = Spool.objects.create(
            filament=self.filament_pla, initial_weight_g=1000, cost=Decimal('20.00'), identifier='B', is_active=True
        )

        master = Project.objects.create(name='Multi Print Master', category=self.category)
        part = ProjectPart.objects.create(project=master, name='Corpo', pieces_per_item=1, order=1)
        mpf = MasterPrintFile.objects.create(
            project=master,
            name='parte_a',
            printer=self.printer1,
            plate=self.plate1,
            estimated_time_seconds=1200,
            produced_quantity=1,
        )
        mpf.project_parts.add(part)
        MasterFilamentUsage.objects.create(master_print_file=mpf, filament=self.filament_pla, grams_used=Decimal('80.00'))

        # Test create_from_template with quantity=3 -> 3 PrintFiles: file 1 gets spool_pla (120->40g), files 2&3 get spool_b
        with CaptureQueriesContext(connection) as ctx:
            res = self.client.post(
                reverse('create_from_template', args=[master.id]),
                {'quantity': '3', 'ignore_warnings': 'true'},
            )
        self.assertEqual(res.status_code, 302)
        self.assertLessEqual(len(ctx), 30)

        new_wo = WorkOrder.objects.exclude(id=seed_wo.id).get(project=master)
        usages = list(
            FilamentUsage.objects.filter(print_file__work_order=new_wo)
            .order_by('print_file__id')
            .values_list('spool_id', flat=True)
        )
        self.assertEqual(usages, [self.spool_pla.id, spool_b.id, spool_b.id])

        # Also test Project.create_work_order()
        wo2 = master.create_work_order(quantity=1)
        self.assertEqual(wo2.print_files.count(), 1)
        self.assertEqual(wo2.filament_summary, 'PLA-101-Bambu')

    def test_print_queue_bulk_update_and_status_bump_global_version(self):
        wo = WorkOrder.objects.create(name='Queue Sync WO', status=WorkOrder.Status.TODO)
        pf1 = PrintFile.objects.create(work_order=wo, name='Q1', printer=self.printer1, queue_position=0, status=PrintFile.Status.TODO)
        pf2 = PrintFile.objects.create(work_order=wo, name='Q2', printer=self.printer1, queue_position=1, status=PrintFile.Status.TODO)

        v0 = get_app_version()
        res_reorder = self.client.post(
            reverse('update_print_queue'),
            data=json.dumps({'printer_id': self.printer2.id, 'file_ids': [pf2.id, pf1.id]}),
            content_type='application/json',
        )
        self.assertEqual(res_reorder.status_code, 200)
        v1 = get_app_version()
        self.assertNotEqual(v1, v0)
        pf1.refresh_from_db()
        pf2.refresh_from_db()
        self.assertEqual((pf2.printer_id, pf2.queue_position), (self.printer2.id, 0))
        self.assertEqual((pf1.printer_id, pf1.queue_position), (self.printer2.id, 1))

        # Completing pf1 while pf2 is still TODO keeps WorkOrder.status == 'TODO', yet version must bump!
        res_done = self.client.post(
            reverse('set_print_file_status', args=[pf1.id]),
            data=json.dumps({'new_status': 'DONE'}),
            content_type='application/json',
        )
        self.assertEqual(res_done.status_code, 200)
        v2 = get_app_version()
        self.assertNotEqual(v2, v1)

    def test_delete_spool_refunds_expense_created_by_add_spool(self):
        pm = PaymentMethod.objects.create(name='Carta', balance=Decimal('100.00'))
        today_str = timezone.now().date().strftime('%Y-%m-%d')

        res_add = self.client.post(
            reverse('add_spool'),
            {
                'filament': self.filament_pla.id,
                'initial_weight_g': '1000',
                'cost': '22.50',
                'purchase_date': today_str,
                'payment_method': pm.id,
            },
        )
        self.assertEqual(res_add.status_code, 302)
        pm.refresh_from_db()
        self.assertEqual(pm.balance, Decimal('77.50'))
        new_spool = Spool.objects.exclude(id__in=[self.spool_pla.id, self.spool_petg.id]).get()
        self.assertEqual(Expense.objects.filter(amount=Decimal('22.50')).count(), 1)

        res_del = self.client.post(reverse('delete_spool', args=[new_spool.id]))
        self.assertEqual(res_del.status_code, 200)
        pm.refresh_from_db()
        self.assertEqual(pm.balance, Decimal('100.00'))
        self.assertFalse(Spool.objects.filter(id=new_spool.id).exists())
        self.assertFalse(Expense.objects.filter(amount=Decimal('22.50')).exists())

    def test_delete_payment_method_blocked_when_used_in_transfer(self):
        pm1 = PaymentMethod.objects.create(name='Conto A', balance=Decimal('50.00'))
        pm2 = PaymentMethod.objects.create(name='Conto B', balance=Decimal('20.00'))
        Transfer.objects.create(source=pm1, destination=pm2, amount=Decimal('10.00'))

        res1 = self.client.post(reverse('delete_payment_method', args=[pm1.id]))
        res2 = self.client.post(reverse('delete_payment_method', args=[pm2.id]))
        self.assertEqual(res1.status_code, 400)
        self.assertEqual(res2.status_code, 400)
        self.assertTrue(PaymentMethod.objects.filter(id=pm1.id).exists())
        self.assertTrue(PaymentMethod.objects.filter(id=pm2.id).exists())

    def test_export_stock_sales_csv_outputs_net_values(self):
        sumup = PaymentMethod.objects.create(name='SumUp')
        StockItem.objects.create(
            name='Portachiavi',
            custom_id='26999',
            quantity=1,
            material_cost=Decimal('1.50'),
            labor_cost=Decimal('0.50'),
            sale_price=Decimal('10.00'),
            payment_method=sumup,
            sold_at=datetime.date(2026, 11, 30),
            status=StockItem.Status.SOLD,
        )
        res = self.client.get(reverse('export_stock_sales_csv'))
        self.assertEqual(res.status_code, 200)
        body = res.content.decode('utf-8-sig')
        lines = body.strip().splitlines()
        self.assertIn('Ricavo Lordo (€);Ricavo Netto (€);Profitto Netto (€)', lines[0])
        self.assertIn('10,00;9,80;7,80', lines[1])

    def test_export_sales_csv_respects_filters_sort_and_net_values(self):
        from django.test import Client

        current_year = timezone.now().year
        prev_year = current_year - 1
        sumup = PaymentMethod.objects.create(name='SumUp')

        StockItem.objects.create(
            name='Portachiavi SumUp',
            custom_id='26901',
            quantity=1,
            material_cost=Decimal('1.50'),
            labor_cost=Decimal('0.50'),
            sale_price=Decimal('10.00'),
            payment_method=sumup,
            sold_at=datetime.date(current_year, 11, 30),
            sold_to='Mario Rossi',
            notes='Nota test',
            status=StockItem.Status.SOLD,
        )
        StockItem.objects.create(
            name='Statuina Da Pagare',
            custom_id='26902',
            quantity=3,
            material_cost=Decimal('2.00'),
            labor_cost=Decimal('1.00'),
            sale_price=Decimal('5.00'),
            payment_method=None,
            sold_at=datetime.date(current_year, 11, 15),
            sold_to='Luigi Bianchi',
            status=StockItem.Status.SOLD,
        )
        StockItem.objects.create(
            name='Vendita Anno Scorso',
            custom_id='25901',
            quantity=2,
            material_cost=Decimal('1.00'),
            labor_cost=Decimal('0.00'),
            sale_price=Decimal('8.00'),
            payment_method=sumup,
            sold_at=datetime.date(prev_year, 5, 10),
            sold_to='Mario Rossi',
            status=StockItem.Status.SOLD,
        )
        StockItem.objects.create(
            name='Articolo A Magazzino',
            custom_id='26999',
            quantity=5,
            material_cost=Decimal('1.00'),
            labor_cost=Decimal('0.00'),
            suggested_price=Decimal('9.00'),
            status=StockItem.Status.IN_STOCK,
        )

        # Unauthenticated request redirects to login
        anon_client = Client()
        res_anon = anon_client.get(reverse('export_sales_csv'))
        self.assertEqual(res_anon.status_code, 302)

        # Dashboard renders export button forwarding active filters/sort but excluding page
        dash_res = self.client.get(
            reverse('sales_dashboard') + '?sold_to=Mario&sort=quantity&order=asc&page=2'
        )
        self.assertEqual(dash_res.status_code, 200)
        dash_html = dash_res.content.decode('utf-8')
        export_url = reverse('export_sales_csv')
        self.assertIn(f'href="{export_url}?', dash_html)
        self.assertIn('sold_to=Mario', dash_html)
        self.assertIn('sort=quantity', dash_html)
        self.assertIn('order=asc', dash_html)
        self.assertNotIn(f'{export_url}?page=', dash_html)
        self.assertNotIn('&amp;page=2', dash_html)

        # Default export (current year): BOM, headers, filename, excludes IN_STOCK and prev_year
        res_default = self.client.get(export_url)
        self.assertEqual(res_default.status_code, 200)
        self.assertTrue(res_default['Content-Type'].startswith('text/csv'))
        self.assertIn(f'attachment; filename="export_vendite_{current_year}_', res_default['Content-Disposition'])
        self.assertTrue(res_default.content.startswith(b'\xef\xbb\xbf'))
        lines = res_default.content.decode('utf-8-sig').strip().splitlines()
        self.assertEqual(len(lines), 3)
        self.assertEqual(
            lines[0],
            'Data Vendita;ID Oggetto;ID Progetto Origine;Categoria Progetto;Oggetto;Quantita;'
            'Venduto a;Metodo Pagamento;Prezzo Unitario Lordo (€);Ricavo Lordo (€);'
            'Commissioni (€);Ricavo Netto (€);Costo Materiali (€);Costo Manodopera (€);'
            'Costo Totale (€);Profitto Netto (€);Note',
        )
        self.assertIn('Portachiavi SumUp', lines[1])
        self.assertIn('10,00;10,00;0,20;9,80;1,50;0,50;2,00;7,80;Nota test', lines[1])
        self.assertIn('Statuina Da Pagare', lines[2])
        self.assertIn('DA PAGARE;5,00;15,00;0,00;15,00;2,00;1,00;3,00;12,00;', lines[2])
        self.assertNotIn('Articolo A Magazzino', res_default.content.decode('utf-8-sig'))
        self.assertNotIn('Vendita Anno Scorso', res_default.content.decode('utf-8-sig'))

        # year=all includes previous year and omits year from filename
        res_all = self.client.get(export_url + '?year=all&sort=quantity&order=asc')
        self.assertEqual(res_all.status_code, 200)
        self.assertIn('attachment; filename="export_vendite_2', res_all['Content-Disposition'])
        all_lines = res_all.content.decode('utf-8-sig').strip().splitlines()
        self.assertEqual(len(all_lines), 4)
        self.assertIn('Portachiavi SumUp', all_lines[1])
        self.assertIn('Vendita Anno Scorso', all_lines[2])
        self.assertIn('Statuina Da Pagare', all_lines[3])

        # Specific year filter
        res_prev = self.client.get(export_url + f'?year={prev_year}')
        self.assertIn(f'attachment; filename="export_vendite_{prev_year}_', res_prev['Content-Disposition'])
        prev_lines = res_prev.content.decode('utf-8-sig').strip().splitlines()
        self.assertEqual(len(prev_lines), 2)
        self.assertIn('Vendita Anno Scorso', prev_lines[1])

        # payment_method=UNPAID filter
        res_unpaid = self.client.get(export_url + '?payment_method=UNPAID')
        unpaid_lines = res_unpaid.content.decode('utf-8-sig').strip().splitlines()
        self.assertEqual(len(unpaid_lines), 2)
        self.assertIn('Statuina Da Pagare', unpaid_lines[1])

        # q, sold_to, and date range filters
        res_q = self.client.get(export_url + '?q=Portachiavi')
        q_lines = res_q.content.decode('utf-8-sig').strip().splitlines()
        self.assertEqual(len(q_lines), 2)
        self.assertIn('Portachiavi SumUp', q_lines[1])

        res_sold_to = self.client.get(export_url + '?sold_to=Bianchi')
        sold_to_lines = res_sold_to.content.decode('utf-8-sig').strip().splitlines()
        self.assertEqual(len(sold_to_lines), 2)
        self.assertIn('Statuina Da Pagare', sold_to_lines[1])

        res_dates = self.client.get(
            export_url + f'?start_date={current_year}-11-20&end_date={current_year}-12-01'
        )
        date_lines = res_dates.content.decode('utf-8-sig').strip().splitlines()
        self.assertEqual(len(date_lines), 2)
        self.assertIn('Portachiavi SumUp', date_lines[1])

    def test_stock_item_online_flag_filter_toggle_and_sale_split(self):
        from django.contrib.auth.models import User

        online_item = StockItem.objects.create(
            name='Vaso Geometrico',
            custom_id='26101',
            quantity=3,
            material_cost=Decimal('3.00'),
            labor_cost=Decimal('1.50'),
            suggested_price=Decimal('12.00'),
            status=StockItem.Status.IN_STOCK,
            is_listed_online=True,
        )
        offline_item = StockItem.objects.create(
            name='Supporto Cuffie',
            custom_id='26102',
            quantity=1,
            material_cost=Decimal('2.00'),
            labor_cost=Decimal('1.00'),
            suggested_price=Decimal('10.00'),
            status=StockItem.Status.IN_STOCK,
            is_listed_online=False,
        )
        sold_item = StockItem.objects.create(
            name='Articolo Venduto',
            custom_id='26103',
            quantity=1,
            material_cost=Decimal('1.00'),
            labor_cost=Decimal('0.50'),
            suggested_price=Decimal('8.00'),
            sale_price=Decimal('8.00'),
            status=StockItem.Status.SOLD,
            is_listed_online=False,
        )

        # Filtri online=1, online=0, ordinamento e preservazione query HTMX
        res_online = self.client.get(reverse('inventory_dashboard') + '?online=1')
        self.assertEqual(res_online.status_code, 200)
        self.assertContains(res_online, 'Vaso Geometrico')
        self.assertNotContains(res_online, 'Supporto Cuffie')
        self.assertContains(res_online, 'online=1')

        res_offline = self.client.get(reverse('inventory_dashboard') + '?online=0')
        self.assertEqual(res_offline.status_code, 200)
        self.assertNotContains(res_offline, 'Vaso Geometrico')
        self.assertContains(res_offline, 'Supporto Cuffie')

        res_sorted = self.client.get(reverse('inventory_dashboard') + '?sort=is_listed_online&order=desc')
        self.assertEqual(res_sorted.status_code, 200)
        page_items = list(res_sorted.context['stock_items'])
        self.assertEqual(page_items[0].id, online_item.id)

        # Toggle rapido: False -> True -> False
        toggle_url = reverse('toggle_stock_item_online', args=[offline_item.id])
        r1 = self.client.post(toggle_url)
        self.assertEqual(r1.status_code, 200)
        self.assertTrue(r1.json()['is_listed_online'])
        offline_item.refresh_from_db()
        self.assertTrue(offline_item.is_listed_online)

        r2 = self.client.post(toggle_url)
        self.assertEqual(r2.status_code, 200)
        self.assertFalse(r2.json()['is_listed_online'])
        offline_item.refresh_from_db()
        self.assertFalse(offline_item.is_listed_online)

        # Oggetto venduto bloccato (400)
        r_sold = self.client.post(reverse('toggle_stock_item_online', args=[sold_item.id]))
        self.assertEqual(r_sold.status_code, 400)

        # Oggetto in lock da altro utente bloccato (409)
        other_user = User.objects.create_user(username='other_inv_user', password='pw')
        offline_item.locked_by = other_user
        offline_item.locked_at = timezone.now()
        offline_item.save()
        r_locked = self.client.post(toggle_url)
        self.assertEqual(r_locked.status_code, 409)
        offline_item.locked_by = None
        offline_item.locked_at = None
        offline_item.save()

        # Modifica tramite update_stock_item (set True)
        r_edit = self.client.post(reverse('update_stock_item', args=[offline_item.id]), {
            'name': offline_item.name,
            'quantity': offline_item.quantity,
            'suggested_price': '10.00',
            'status': StockItem.Status.IN_STOCK,
            'is_listed_online': 'on',
        })
        self.assertEqual(r_edit.status_code, 200)
        offline_item.refresh_from_db()
        self.assertTrue(offline_item.is_listed_online)

        # Vendita parziale di online_item (3 -> 2 rimasti online, 1 venduto con is_listed_online=False)
        r_partial = self.client.post(reverse('update_stock_item', args=[online_item.id]), {
            'name': online_item.name,
            'quantity': online_item.quantity,
            'suggested_price': '12.00',
            'status': StockItem.Status.SOLD,
            'quantity_to_sell': 1,
            'sale_price': '12.00',
        })
        self.assertEqual(r_partial.status_code, 200)
        online_item.refresh_from_db()
        self.assertEqual(online_item.quantity, 2)
        self.assertTrue(online_item.is_listed_online)
        sold_split = StockItem.objects.filter(name='Vaso Geometrico', status=StockItem.Status.SOLD).first()
        self.assertIsNotNone(sold_split)
        self.assertFalse(sold_split.is_listed_online)

        # Vendita totale di offline_item -> is_listed_online azzerato
        r_full = self.client.post(reverse('update_stock_item', args=[offline_item.id]), {
            'name': offline_item.name,
            'quantity': offline_item.quantity,
            'suggested_price': '10.00',
            'status': StockItem.Status.SOLD,
            'quantity_to_sell': 1,
            'sale_price': '10.00',
        })
        self.assertEqual(r_full.status_code, 200)
        offline_item.refresh_from_db()
        self.assertEqual(offline_item.status, StockItem.Status.SOLD)
        self.assertFalse(offline_item.is_listed_online)

        # CSV include colonna Online
        csv_res = self.client.get(reverse('export_stock_sales_csv'))
        self.assertEqual(csv_res.status_code, 200)
        csv_lines = csv_res.content.decode('utf-8-sig').strip().splitlines()
        self.assertIn('Stato;Online;Quantita', csv_lines[0])
        self.assertTrue(any('Vaso Geometrico;A Magazzino;Sì;2;' in line for line in csv_lines[1:]))
