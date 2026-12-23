# in app_3dmage_management/tests.py

from django.test import TestCase
from .models import WorkOrder, PrintFile, Project, ProjectPart, StockItem

class WorkOrderModelTests(TestCase):

    def test_progress_percentage_no_files(self):
        """Verifica che la percentuale di avanzamento sia 0 se non ci sono file di stampa."""
        # 1. Preparazione: Crea un progetto senza file
        work_order = WorkOrder.objects.create(name="Progetto Vuoto")

        # 2. Azione: Accedi alla proprietà
        progress = work_order.progress_percentage

        # 3. Verifica: Il risultato deve essere 0
        self.assertEqual(progress, 0)

    def test_progress_percentage_half_done(self):
        """Verifica il calcolo della percentuale con metà dei file completati."""
        # 1. Preparazione: Crea un progetto e 4 file associati
        work_order = WorkOrder.objects.create(name="Progetto a Metà")
        PrintFile.objects.create(work_order=work_order, name="file1", status=PrintFile.Status.DONE)
        PrintFile.objects.create(work_order=work_order, name="file2", status=PrintFile.Status.DONE)
        PrintFile.objects.create(work_order=work_order, name="file3", status=PrintFile.Status.TODO)
        PrintFile.objects.create(work_order=work_order, name="file3_b", status=PrintFile.Status.TODO)
        PrintFile.objects.create(work_order=work_order, name="file4", status=PrintFile.Status.FAILED)

        # 2. Azione: Accedi alla proprietà
        progress = work_order.progress_percentage

        # 3. Verifica: 2 file su 4 (validi) sono 'DONE', quindi ci aspettiamo il 50%. I FALLITI sono esclusi.
        self.assertEqual(progress, 50)

    def test_progress_percentage_all_done(self):
        """Verifica che la percentuale sia 100 se tutti i file sono completati."""
        # 1. Preparazione
        work_order = WorkOrder.objects.create(name="Progetto Finito")
        PrintFile.objects.create(work_order=work_order, name="file1", status=PrintFile.Status.DONE)
        PrintFile.objects.create(work_order=work_order, name="file2", status=PrintFile.Status.DONE)

        # 2. Azione
        progress = work_order.progress_percentage

        # 3. Verifica
        self.assertEqual(progress, 100)


from .models import PaymentMethod, Expense, ExpenseCategory
from django.utils import timezone
from django.urls import reverse

class ExpenseAccountingTests(TestCase):
    def setUp(self):
        from django.contrib.auth.models import User
        self.user = User.objects.create_user(username='testuser', password='password')
        self.client.force_login(self.user)
        self.category = ExpenseCategory.objects.create(name="Materiali")
        self.payment_method = PaymentMethod.objects.create(name="Cassa", balance=100.00)


    def test_add_expense_deducts_balance(self):
        response = self.client.post(reverse('add_expense'), {
            'description': 'Spesa 1',
            'amount': '20.00',
            'category': self.category.id,
            'payment_method': self.payment_method.id,
            'expense_date': timezone.now().date().strftime('%Y-%m-%d'),
        })
        self.payment_method.refresh_from_db()
        self.assertEqual(float(self.payment_method.balance), 80.00)



    def test_edit_expense_adjusts_balance(self):
        expense = Expense.objects.create(
            description='Spesa 1',
            amount=20.00,
            category=self.category,
            payment_method=self.payment_method,
            expense_date=timezone.now().date()
        )
        self.payment_method.balance = 80.00
        self.payment_method.save()

        response = self.client.post(reverse('edit_expense', args=[expense.id]), {
            'description': 'Spesa 1 Modificata',
            'amount': '30.00',
            'category': self.category.id,
            'payment_method': self.payment_method.id,
            'expense_date': timezone.now().date().strftime('%Y-%m-%d'),
        })
        
        self.payment_method.refresh_from_db()
        self.assertEqual(float(self.payment_method.balance), 70.00)


class PrintFileCloningTests(TestCase):
    def setUp(self):
        from django.contrib.auth.models import User
        self.user = User.objects.create_user(username='testuser', password='password')
        self.client.force_login(self.user)
        self.project = Project.objects.create(name="Progetto Master Test")
        self.part = ProjectPart.objects.create(project=self.project, name="Parte Superiore", order=1)
        self.work_order = WorkOrder.objects.create(name="Ordine Test", project=self.project)
        self.print_file = PrintFile.objects.create(
            work_order=self.work_order,
            name="file_originale.gcode",
            project_part=self.part,
            produced_quantity=3
        )

    def test_clone_print_file_retains_part_and_quantity(self):
        import json
        response = self.client.post(
            reverse('clone_print_file'),
            data=json.dumps({'file_id': self.print_file.id, 'count': 1}),
            content_type='application/json'
        )
        self.assertEqual(response.status_code, 200)
        
        # Verify that the cloned print file has the correct project_part and produced_quantity
        cloned_file = PrintFile.objects.filter(name__contains="file_originale").exclude(id=self.print_file.id).first()
        self.assertIsNotNone(cloned_file)
        self.assertEqual(cloned_file.project_part, self.part)
        self.assertEqual(cloned_file.produced_quantity, 3)


from .models import Note, Notification, Spool, Filament, Printer, MasterPrintFile
from datetime import timedelta

class NoteAndNotificationTests(TestCase):
    def setUp(self):
        from django.contrib.auth.models import User
        self.user = User.objects.create_user(username='admin', password='password')
        self.client.force_login(self.user)

    def test_quick_add_note(self):
        response = self.client.post(reverse('quick_add_note'), {
            'title': 'Comprare colla stick',
            'category': 'PURCHASE',
            'priority': 'HIGH'
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Note.objects.count(), 1)
        note = Note.objects.first()
        self.assertEqual(note.title, 'Comprare colla stick')
        self.assertEqual(note.category, 'PURCHASE')
        self.assertEqual(note.priority, 'HIGH')
        self.assertFalse(note.is_completed)

    def test_toggle_note(self):
        note = Note.objects.create(title='Pulire piatto stampante', category='MAINTENANCE')
        self.assertFalse(note.is_completed)
        self.assertIsNone(note.completed_at)

        response = self.client.post(reverse('toggle_note', args=[note.id]))
        self.assertEqual(response.status_code, 200)
        note.refresh_from_db()
        self.assertTrue(note.is_completed)
        self.assertIsNotNone(note.completed_at)

        # Toggle back
        response = self.client.post(reverse('toggle_note', args=[note.id]))
        self.assertEqual(response.status_code, 200)
        note.refresh_from_db()
        self.assertFalse(note.is_completed)
        self.assertIsNone(note.completed_at)

    def test_api_quick_notes(self):
        filament = Filament.objects.create(
            material='PLA',
            color_code='01',
            brand='Sunlu',
            color_name='Rosso',
            color_hex='#FF0000',
        )
        printer = Printer.objects.create(name='Bambu A1 Mini')
        wo = WorkOrder.objects.create(name='Ordine Test Note', custom_id='WO-42')

        detailed_note = Note.objects.create(
            title='Nota attiva 1',
            description='Controllare ugello e ordinare 2 bobine',
            priority=Note.Priority.HIGH,
            filament=filament,
            printer=printer,
            work_order=wo,
            is_completed=False,
        )
        Note.objects.create(title='Nota attiva 2', is_completed=False)
        Note.objects.create(title='Nota completata', is_completed=True)

        response = self.client.get(reverse('api_quick_notes'))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['count'], 2)
        self.assertEqual(len(data['notes']), 2)

        by_id = {n['id']: n for n in data['notes']}
        payload = by_id[detailed_note.id]
        self.assertEqual(payload['description'], 'Controllare ugello e ordinare 2 bobine')
        self.assertEqual(payload['priority'], Note.Priority.HIGH)
        self.assertEqual(payload['priority_label'], 'Alta')
        link_types = {link['type']: link for link in payload['links']}
        self.assertEqual(link_types['filament']['label'], str(filament))
        self.assertEqual(link_types['filament']['color_hex'], '#FF0000')
        self.assertEqual(link_types['printer']['label'], 'Bambu A1 Mini')
        self.assertEqual(link_types['work_order']['url'], reverse('project_detail', args=[wo.id]))

        dashboard_response = self.client.get(reverse('notes_dashboard'))
        self.assertEqual(dashboard_response.status_code, 200)

    def test_smart_notifications_generation(self):
        # 1. Nota scaduta
        yesterday = timezone.now().date() - timedelta(days=1)
        Note.objects.create(title='Ordinare PLA SUNLU Giallo', due_date=yesterday, is_completed=False)

        # 2. Bobina con meno di 150g
        filament = Filament.objects.create(material='PLA', color_code='01', brand='Sunlu', color_name='Rosso', color_hex='#FF0000')
        Spool.objects.create(filament=filament, initial_weight_g=100, cost=20.00, is_active=True)


        # 3. Ordine in ritardo
        WorkOrder.objects.create(name='Ordine Scaduto', status='PRINTING', delivery_date=yesterday)


        # Chiamata API notifiche
        response = self.client.get(reverse('api_get_notifications'))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertGreaterEqual(data['count'], 3)

        # Segna tutte come lette
        mark_res = self.client.post(reverse('api_mark_notifications_as_read'))
        self.assertEqual(mark_res.status_code, 200)
        self.assertEqual(Notification.objects.filter(is_read=False).count(), 0)

    def test_notes_dashboard_and_filters(self):
        Note.objects.create(title='Comprare colla', category='PURCHASE', is_completed=False)
        Note.objects.create(title='Manutenzione ugello', category='MAINTENANCE', is_completed=True)

        # GET dashboard standard
        res = self.client.get(reverse('notes_dashboard'))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Comprare colla')

        # Filtro completate
        res = self.client.get(reverse('notes_dashboard') + '?status=completed')
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Manutenzione ugello')

        # Richiesta HTMX parziale
        res_htmx = self.client.get(reverse('notes_dashboard'), HTTP_HX_REQUEST='true')
        self.assertEqual(res_htmx.status_code, 200)
        self.assertTemplateUsed(res_htmx, 'app_3dmage_management/partials/notes_list.html')

    def test_note_edit_and_delete(self):
        note = Note.objects.create(title='Titolo Vecchio', category='GENERAL')
        
        # Details
        res = self.client.get(reverse('get_note_details', args=[note.id]))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()['title'], 'Titolo Vecchio')

        # Edit
        edit_res = self.client.post(reverse('edit_note', args=[note.id]), {
            'title': 'Titolo Aggiornato',
            'category': 'GENERAL',
            'priority': 'URGENT',
        })
        self.assertEqual(edit_res.status_code, 200)
        note.refresh_from_db()
        self.assertEqual(note.title, 'Titolo Aggiornato')
        self.assertEqual(note.priority, 'URGENT')

        # Delete
        del_res = self.client.post(reverse('delete_note', args=[note.id]), HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(del_res.status_code, 200)
        self.assertEqual(Note.objects.count(), 0)

    def test_create_from_template_with_specific_gcode_variant(self):
        import json
        printer = Printer.objects.create(name='Bambu X1C', model='X1C')
        project = Project.objects.create(name='Halloween Reaper Project')

        part = ProjectPart.objects.create(project=project, name='Grim Reaper', order=1)

        # File 1: variante singola (1 pz)
        file_1 = MasterPrintFile.objects.create(
            name='grim_reaper_1pz.gcode',
            printer=printer,
            project=project,
            produced_quantity=1
        )
        file_1.project_parts.add(part)

        # File 2: variante multipla (4 pz)
        file_4 = MasterPrintFile.objects.create(
            name='grim_reaper_4pz.gcode',
            printer=printer,
            project=project,
            produced_quantity=4
        )
        file_4.project_parts.add(part)

        # Creazione ordine selezionando esplicitamente la variante da 4 pz per qty 4
        batch_payload = [{
            'quantity': 4,
            'printers': {str(part.id): str(printer.id)},
            'files': {str(part.id): str(file_4.id)}
        }]

        response = self.client.post(
            reverse('create_from_template', args=[project.id]),
            {
                'batch_data': json.dumps(batch_payload),
                'ignore_warnings': 'true',
            }
        )
        self.assertEqual(response.status_code, 302)

        # Verifica WorkOrder creato
        wo = WorkOrder.objects.filter(project=project).latest('created_at')
        self.assertEqual(wo.quantity, 4)
        
        # Dev'essere stato creato ESATTAMENTE 1 PrintFile (il file da 4 pz moltiplicatore ceil(4/4) = 1)
        # e NON devono esserci duplicati o file da 1 pz!
        print_files = PrintFile.objects.filter(work_order=wo)
        self.assertEqual(print_files.count(), 1)
        self.assertIn('grim_reaper_4pz', print_files.first().name)

    def test_notifications_dashboard_and_clear(self):
        Notification.objects.create(message='Notifica 1', level='INFO', is_read=False)
        Notification.objects.create(message='Notifica 2', level='WARNING', is_read=True)

        res = self.client.get(reverse('notifications_dashboard'))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Notifica 1')

        res_read = self.client.get(reverse('notifications_dashboard') + '?status=read')
        self.assertEqual(res_read.status_code, 200)
        self.assertContains(res_read, 'Notifica 2')

        res_clear = self.client.post(reverse('clear_all_notifications'))
        self.assertEqual(res_clear.status_code, 302)
        self.assertEqual(Notification.objects.count(), 0)

    def test_sales_sort_by_quantity(self):
        StockItem.objects.create(name='Item A', quantity=2, status='SOLD', sold_at=timezone.now().date())
        StockItem.objects.create(name='Item B', quantity=10, status='SOLD', sold_at=timezone.now().date())

        res = self.client.get(reverse('sales_dashboard') + '?sort=quantity&order=asc')
        self.assertEqual(res.status_code, 200)
        items = list(res.context['sold_items'])
        self.assertEqual(items[0].quantity, 2)
        self.assertEqual(items[1].quantity, 10)

        res_desc = self.client.get(reverse('sales_dashboard') + '?sort=quantity&order=desc')
        self.assertEqual(res_desc.status_code, 200)
        items_desc = list(res_desc.context['sold_items'])
        self.assertEqual(items_desc[0].quantity, 10)
        self.assertEqual(items_desc[1].quantity, 2)

    def test_work_order_parts_completion_calculation(self):
        project = Project.objects.create(name='Scatola con Coperchio')
        part_base = ProjectPart.objects.create(project=project, name='Base', pieces_per_item=1)
        part_lid = ProjectPart.objects.create(project=project, name='Coperchio', pieces_per_item=1)
        part_feet = ProjectPart.objects.create(project=project, name='Piedini', pieces_per_item=4)

        wo = WorkOrder.objects.create(project=project, name='Scatola con Coperchio', quantity=2)

        file_base = PrintFile.objects.create(work_order=wo, project_part=part_base, name='Base File', produced_quantity=2, actual_quantity=2, status='DONE')
        file_lid = PrintFile.objects.create(work_order=wo, project_part=part_lid, name='Lid File', produced_quantity=2, actual_quantity=2, status='DONE')
        file_feet = PrintFile.objects.create(work_order=wo, project_part=part_feet, name='Feet File', produced_quantity=4, actual_quantity=4, status='DONE')

        # Con 2 basi, 2 coperchi, ma solo 4 piedini (ne servivano 8 per 2 oggetti):
        # Oggetti finiti completi = 4 // 4 = 1 oggetto finito! Non 2!
        self.assertEqual(wo.completed_items, 1)
        self.assertEqual(wo.total_objects_printed, 1)

        # Se stampiamo un altro piatto di 4 piedini (totale 8 piedini):
        PrintFile.objects.create(work_order=wo, project_part=part_feet, name='Feet File 2', produced_quantity=4, actual_quantity=4, status='DONE')
        self.assertEqual(wo.completed_items, 2)
        self.assertEqual(wo.total_objects_printed, 2)

    def test_print_file_status_prepare(self):
        wo = WorkOrder.objects.create(name='Test Prep', status=WorkOrder.Status.TODO)
        pf = PrintFile.objects.create(work_order=wo, name='Gcode Prep', status=PrintFile.Status.PREPARE)
        self.assertEqual(pf.status, 'PREPARE')
        self.assertEqual(pf.get_status_display(), 'Da Preparare')

        # Verifica che non sia considerato stampato o completabile
        wo.sync_status()
        self.assertEqual(wo.status, WorkOrder.Status.TODO)
        
        # In coda di stampa sono presi solo TODO e PRINTING
        active_in_queue = PrintFile.objects.filter(
            status__in=['TODO', 'PRINTING'],
            work_order__status__in=['TODO', 'PRINTING']
        )
        self.assertNotIn(pf, active_in_queue)

    def test_single_part_name_matches_project(self):
        from django.contrib.auth.models import User
        user = User.objects.create_user('testu', 'test@example.com', 'pass123')
        self.client.force_login(user)

        res = self.client.post('/library/add/', {
            'name': 'Vaso Geometrico',
            'initial_parts_count': 1,
            'output_names[]': ['Vaso Geometrico'],
            'output_quantities[]': [1]
        })
        self.assertEqual(res.status_code, 302)
        proj = Project.objects.get(name='Vaso Geometrico')
        parts = proj.parts.all()
        self.assertEqual(parts.count(), 1)
        self.assertEqual(parts.first().name, 'Vaso Geometrico')


class SmartNotificationRedesignTests(TestCase):
    def setUp(self):
        from django.contrib.auth.models import User
        from django.core.cache import cache
        cache.clear()
        self.user = User.objects.create_user(username='notif_admin', password='password')
        self.client.force_login(self.user)

    def test_read_or_dismissed_never_regenerates_even_after_24h(self):
        from .views.notifications import generate_smart_alerts

        yesterday = timezone.now().date() - timedelta(days=1)
        Note.objects.create(title='Comprare ugelli', due_date=yesterday, is_completed=False)

        generate_smart_alerts(force=True)
        notif = Notification.objects.get(alert_key__startswith='note:')
        self.assertFalse(notif.is_read)

        # Marca letta e simula > 24h di distanza
        self.client.post(reverse('api_mark_notification_read', args=[notif.id]))
        notif.refresh_from_db()
        self.assertTrue(notif.is_read)
        Notification.objects.filter(pk=notif.pk).update(created_at=timezone.now() - timedelta(days=3))

        generate_smart_alerts(force=True)
        self.assertEqual(Notification.objects.filter(alert_key=notif.alert_key).count(), 1)
        notif.refresh_from_db()
        self.assertTrue(notif.is_read)

        # Ignora tramite delete endpoint -> soft dismiss, mai rigenerata
        self.client.post(reverse('api_delete_notification', args=[notif.id]))
        notif.refresh_from_db()
        self.assertTrue(notif.is_dismissed)

        generate_smart_alerts(force=True)
        notif.refresh_from_db()
        self.assertTrue(notif.is_dismissed)
        res = self.client.get(reverse('api_get_notifications'))
        self.assertEqual(res.json()['count'], 0)

    def test_severity_escalation_reopens_note_and_spool_summary(self):
        from .views.notifications import generate_smart_alerts

        today = timezone.now().date()
        note = Note.objects.create(title='Controllo cinghie', due_date=today, is_completed=False)
        filament = Filament.objects.create(material='PLA', color_code='01', brand='Sunlu', color_name='Nero', color_hex='#000000')
        spool = Spool.objects.create(filament=filament, initial_weight_g=100, cost=15, is_active=True)

        generate_smart_alerts(force=True)
        note_notif = Notification.objects.get(alert_key=f'note:{note.id}')
        spool_notif = Notification.objects.get(alert_key='summary:spools_low')
        self.assertEqual(note_notif.level, Notification.NotificationLevel.WARNING)
        self.assertEqual(spool_notif.level, Notification.NotificationLevel.WARNING)

        # Marca tutto letto
        self.client.post(reverse('api_mark_notifications_as_read'))

        # Peggioramento: nota diventa scaduta e bobina arriva a 0g
        note.due_date = today - timedelta(days=1)
        note.save()
        spool.weight_adjustment = -100
        spool.save()

        generate_smart_alerts(force=True)
        note_notif.refresh_from_db()
        spool_notif.refresh_from_db()
        self.assertFalse(note_notif.is_read)
        self.assertEqual(note_notif.level, Notification.NotificationLevel.DANGER)
        self.assertFalse(spool_notif.is_read)
        self.assertEqual(spool_notif.level, Notification.NotificationLevel.DANGER)

    def test_spool_and_raw_material_summaries_silent_update_and_reopen_on_new_item(self):
        from .models import RawMaterial, RawMaterialPurchase, WorkOrderRawMaterial
        from .views.notifications import generate_smart_alerts

        filament = Filament.objects.create(material='PETG', color_code='02', brand='Prusa', color_name='Blu', color_hex='#0000FF')
        s1 = Spool.objects.create(filament=filament, initial_weight_g=120, cost=20, is_active=True)
        s2 = Spool.objects.create(filament=filament, initial_weight_g=90, cost=20, is_active=True)
        s3 = Spool.objects.create(filament=filament, initial_weight_g=60, cost=20, is_active=True)

        m1 = RawMaterial.objects.create(name='Viti M3')
        m2 = RawMaterial.objects.create(name='Dadi M3')
        m3 = RawMaterial.objects.create(name='Calamite')

        generate_smart_alerts(force=True)
        spool_notifs = Notification.objects.filter(alert_key='summary:spools_low')
        mat_notifs = Notification.objects.filter(alert_key='summary:raw_materials_low')
        self.assertEqual(spool_notifs.count(), 1)
        self.assertEqual(mat_notifs.count(), 1)
        self.assertIn('3 bobine sotto soglia', spool_notifs.first().message)
        self.assertIn('3 materie prime esaurite', mat_notifs.first().message)

        # Segna come lette
        self.client.post(reverse('api_mark_notifications_as_read'))

        # Cambio peso di una bobina gia segnalata -> aggiorna in place ma resta letta
        s1.weight_adjustment = -30
        s1.save()
        generate_smart_alerts(force=True)
        spool_n = spool_notifs.first()
        self.assertTrue(spool_n.is_read)

        # Una nuova bobina scende sotto soglia e una quarta materia prima si esaurisce -> riaprono
        s4 = Spool.objects.create(filament=filament, initial_weight_g=80, cost=20, is_active=True)
        m4 = RawMaterial.objects.create(name='Molle')
        generate_smart_alerts(force=True)
        spool_n.refresh_from_db()
        mat_n = mat_notifs.first()
        self.assertFalse(spool_n.is_read)
        self.assertIn('4 bobine', spool_n.message)
        self.assertFalse(mat_n.is_read)
        self.assertIn('4 materie prime', mat_n.message)

    def test_auto_resolve_and_recurrence(self):
        from .models import RawMaterial, RawMaterialPurchase
        from .views.notifications import generate_smart_alerts

        yesterday = timezone.now().date() - timedelta(days=1)
        note = Note.objects.create(title='Spedire pacco', due_date=yesterday, is_completed=False)
        wo = WorkOrder.objects.create(name='Ordine Urgente', status=WorkOrder.Status.TODO, delivery_date=yesterday)
        filament = Filament.objects.create(material='PLA', color_code='03', brand='Sunlu', color_name='Verde', color_hex='#00FF00')
        spool = Spool.objects.create(filament=filament, initial_weight_g=100, cost=10, is_active=True)
        mat = RawMaterial.objects.create(name='Colla cianoacrilica')

        generate_smart_alerts(force=True)
        self.assertEqual(self.client.get(reverse('api_get_notifications')).json()['count'], 4)

        # Risolvi tutto
        note.is_completed = True
        note.save()
        wo.status = WorkOrder.Status.DONE
        wo.save()
        spool.is_active = False
        spool.save()
        RawMaterialPurchase.objects.create(raw_material=mat, quantity=10, cost=5)

        generate_smart_alerts(force=True)
        self.assertEqual(self.client.get(reverse('api_get_notifications')).json()['count'], 0)
        self.assertEqual(Notification.objects.filter(is_resolved=False).count(), 0)

        # Riapri la nota -> notifica si riattiva come non letta
        note.is_completed = False
        note.save()
        generate_smart_alerts(force=True)
        note_n = Notification.objects.get(alert_key=f'note:{note.id}')
        self.assertFalse(note_n.is_resolved)
        self.assertFalse(note_n.is_read)

    def test_clear_all_silences_active_smart_alerts(self):
        from .views.notifications import generate_smart_alerts

        yesterday = timezone.now().date() - timedelta(days=1)
        Note.objects.create(title='Nota persistente', due_date=yesterday, is_completed=False)
        Notification.objects.create(message='Manuale', level='INFO', is_read=False)

        generate_smart_alerts(force=True)
        self.assertEqual(Notification.objects.count(), 2)

        res = self.client.post(reverse('clear_all_notifications'))
        self.assertEqual(res.status_code, 302)

        # La notifica manuale e' eliminata, quella smart e' soft-dismissed e non ricompare
        self.assertFalse(Notification.objects.filter(alert_key__isnull=True).exists())
        smart_n = Notification.objects.get(alert_key__startswith='note:')
        self.assertTrue(smart_n.is_dismissed)

        generate_smart_alerts(force=True)
        smart_n.refresh_from_db()
        self.assertTrue(smart_n.is_dismissed)
        self.assertEqual(self.client.get(reverse('api_get_notifications')).json()['count'], 0)

    def test_notification_settings_controls_generation(self):
        from .models import RawMaterial, WorkOrderRawMaterial
        from .views.notifications import generate_smart_alerts

        yesterday = timezone.now().date() - timedelta(days=1)
        Note.objects.create(title='Nota disattivabile', due_date=yesterday, is_completed=False)
        filament = Filament.objects.create(material='PLA', color_code='04', brand='eSun', color_name='Bianco', color_hex='#FFFFFF')
        Spool.objects.create(filament=filament, initial_weight_g=100, cost=15, is_active=True)

        mat_unused = RawMaterial.objects.create(name='Scatola inutilizzata')
        mat_needed = RawMaterial.objects.create(name='Inserto M4')
        wo = WorkOrder.objects.create(name='Ordine con inserto', status=WorkOrder.Status.TODO)
        WorkOrderRawMaterial.objects.create(work_order=wo, raw_material=mat_needed, quantity=2)

        # Salva impostazioni: disabilita note, soglia bobina 50g, solo materie prime per ordini attivi
        res = self.client.post(reverse('update_notification_settings'), {
            'notif_enable_orders': 'on',
            'notif_enable_spools': 'on',
            'notif_spool_threshold_g': '50',
            'notif_enable_raw_materials': 'on',
            'notif_raw_materials_active_only': 'on',
        })
        self.assertEqual(res.status_code, 302)

        self.assertFalse(Notification.objects.filter(alert_key__startswith='note:', is_resolved=False).exists())
        self.assertFalse(Notification.objects.filter(alert_key='summary:spools_low', is_resolved=False).exists())
        mat_n = Notification.objects.get(alert_key='summary:raw_materials_low', is_resolved=False)
        self.assertIn('Inserto M4', mat_n.message)
        self.assertNotIn('Scatola inutilizzata', mat_n.message)

    def test_30_day_cleanup_preserves_unresolved_tombstones(self):
        from .views.notifications import generate_smart_alerts

        old_date = timezone.now() - timedelta(days=35)
        resolved = Notification.objects.create(
            alert_key='note:9999',
            category=Notification.NotificationCategory.NOTE,
            message='Vecchia risolta',
            is_read=True,
            is_resolved=True,
            created_at=old_date,
        )
        manual_read = Notification.objects.create(
            message='Manuale letta vecchia',
            is_read=True,
            created_at=old_date,
        )
        tombstone = Notification.objects.create(
            alert_key='order:9999',
            category=Notification.NotificationCategory.NOTE,
            level=Notification.NotificationLevel.DANGER,
            message='Nota ignorata vecchia',
            is_read=True,
            is_dismissed=True,
            is_resolved=False,
            created_at=old_date,
        )
        # Simula un ordine attivo collegato a order:9999? Non serve per tombstone non ancora risolto se non usiamo order:9999 in active_alert_keys;
        # verifichiamo con una nota reale cosi non viene auto-risolta!
        yesterday = timezone.now().date() - timedelta(days=1)
        real_note = Note.objects.create(title='Nota ignorata da 35 giorni', due_date=yesterday, is_completed=False)
        tombstone.alert_key = f'note:{real_note.id}'
        tombstone.save()

        generate_smart_alerts(force=True)
        self.assertFalse(Notification.objects.filter(pk=resolved.pk).exists())
        self.assertFalse(Notification.objects.filter(pk=manual_read.pk).exists())
        self.assertTrue(Notification.objects.filter(pk=tombstone.pk).exists())
        tombstone.refresh_from_db()
        self.assertTrue(tombstone.is_dismissed)


class CustomIdProgressiveTests(TestCase):
    def setUp(self):
        from django.contrib.auth.models import User
        self.user = User.objects.create_user('testuser_customid', 'test@example.com', 'pass123')
        self.client.force_login(self.user)
        self.current_year_prefix = timezone.now().strftime('%y')

    def test_get_next_custom_id_basic(self):
        from .models import get_next_custom_id
        # Inizialmente deve essere YY001
        expected_first = f"{self.current_year_prefix}001"
        self.assertEqual(get_next_custom_id(), expected_first)

    def test_manual_stock_item_progressive(self):
        res1 = self.client.post(reverse('add_stock_item'), {
            'name': 'Oggetto Manuale 1',
            'quantity': 1,
            'material_cost': '5.00',
            'labor_cost': '2.00',
            'suggested_price': '15.00'
        })
        self.assertEqual(res1.status_code, 200)
        item1 = StockItem.objects.get(name='Oggetto Manuale 1')
        self.assertEqual(item1.custom_id, f"{self.current_year_prefix}001")

        res2 = self.client.post(reverse('add_stock_item'), {
            'name': 'Oggetto Manuale 2',
            'quantity': 2,
            'material_cost': '10.00',
            'labor_cost': '4.00',
            'suggested_price': '25.00'
        })
        self.assertEqual(res2.status_code, 200)
        item2 = StockItem.objects.get(name='Oggetto Manuale 2')
        self.assertEqual(item2.custom_id, f"{self.current_year_prefix}002")

    def test_complete_work_order_after_manual_stock_item(self):
        """
        Verifica che completando un ordine di lavoro DOPO aver aggiunto oggetti manuali,
        gli oggetti a magazzino dell'ordine prendano il progressivo successivo
        e NON ripartano dallo stesso ID degli oggetti inseriti a mano.
        """
        import json
        # 1. Aggiungi un oggetto manuale -> deve avere YY001
        self.client.post(reverse('add_stock_item'), {
            'name': 'Manuale 1',
            'quantity': 1,
            'material_cost': '5.00',
            'labor_cost': '2.00',
            'suggested_price': '15.00'
        })
        manual_item = StockItem.objects.get(name='Manuale 1')
        self.assertEqual(manual_item.custom_id, f"{self.current_year_prefix}001")

        # 2. Crea e completa un ordine di lavoro
        wo = WorkOrder.objects.create(name='Ordine Test 1', quantity=1)
        outputs_data = json.dumps([{'name': 'Prodotto Da Ordine', 'quantity': 1}])

        res = self.client.post(reverse('complete_project', args=[wo.id]), {
            'outputs_data': outputs_data,
            'labor_cost': '0.00'
        })
        self.assertEqual(res.status_code, 302)

        wo.refresh_from_db()
        self.assertEqual(wo.custom_id, f"{self.current_year_prefix}002")

        order_stock_item = StockItem.objects.get(work_order=wo)
        # Non deve essere YY001 (che appartiene al manuale), ma YY002!
        self.assertEqual(order_stock_item.custom_id, f"{self.current_year_prefix}002")

        # 3. Aggiungi un altro oggetto manuale -> deve avere YY003
        self.client.post(reverse('add_stock_item'), {
            'name': 'Manuale 2',
            'quantity': 1,
            'material_cost': '5.00',
            'labor_cost': '2.00',
            'suggested_price': '15.00'
        })
        manual_item2 = StockItem.objects.get(name='Manuale 2')
        self.assertEqual(manual_item2.custom_id, f"{self.current_year_prefix}003")

        # 4. Crea e completa un secondo ordine con due output
        wo2 = WorkOrder.objects.create(name='Ordine Test 2', quantity=1)
        outputs_data2 = json.dumps([
            {'name': 'Parte A', 'quantity': 1},
            {'name': 'Parte B', 'quantity': 1}
        ])
        res2 = self.client.post(reverse('complete_project', args=[wo2.id]), {
            'outputs_data': outputs_data2,
            'labor_cost': '0.00'
        })
        self.assertEqual(res2.status_code, 302)

        wo2.refresh_from_db()
        self.assertEqual(wo2.custom_id, f"{self.current_year_prefix}004")

        order_items = StockItem.objects.filter(work_order=wo2)
        self.assertEqual(order_items.count(), 2)
        for it in order_items:
            self.assertEqual(it.custom_id, f"{self.current_year_prefix}004")


class PaymentFeeCalculationTests(TestCase):
    def setUp(self):
        from .models import PaymentMethod
        self.satispay = PaymentMethod.objects.create(name='Satispay Business')
        self.sumup = PaymentMethod.objects.create(name='SumUp')

    def test_satispay_business_fees(self):
        import datetime
        from decimal import Decimal

        # 10.00€ dal 04/09/2026 -> 0.95% = 0.095 -> 0.10€ fee -> 9.90€ netto
        item_10 = StockItem(
            name='Oggetto 10',
            quantity=1,
            sale_price=Decimal('10.00'),
            payment_method=self.satispay,
            sold_at=datetime.date(2026, 11, 30),
        )
        self.assertEqual(item_10.get_net_revenue(), Decimal('9.90'))

        # 10.00€ senza sold_at (nuova vendita di default) -> 9.90€ netto
        item_10_nodate = StockItem(
            name='Oggetto 10 NoData',
            quantity=1,
            sale_price=Decimal('10.00'),
            payment_method=self.satispay,
        )
        self.assertEqual(item_10_nodate.get_net_revenue(), Decimal('9.90'))

        # 9.99€ dal 04/09/2026 -> 0% fee -> 9.99€ netto
        item_under_10 = StockItem(
            name='Oggetto 9.99',
            quantity=1,
            sale_price=Decimal('9.99'),
            payment_method=self.satispay,
            sold_at=datetime.date(2026, 11, 30),
        )
        self.assertEqual(item_under_10.get_net_revenue(), Decimal('9.99'))

        # 30.00€ dal 04/09/2026 -> 0.95% = 0.285 -> 0.29€ fee -> 29.71€ netto
        item_30 = StockItem(
            name='Oggetto 30',
            quantity=3,
            sale_price=Decimal('10.00'),
            payment_method=self.satispay,
            sold_at=datetime.date(2026, 11, 30),
        )
        self.assertEqual(item_30.get_net_revenue(), Decimal('29.71'))

        # Storico (< 2026-09-04): 10.00€ -> 1% = 0.10€ -> 9.90€ netto
        item_hist_10 = StockItem(
            name='Oggetto Storico 10',
            quantity=1,
            sale_price=Decimal('10.00'),
            payment_method=self.satispay,
            sold_at=datetime.date(2026, 9, 3),
        )
        self.assertEqual(item_hist_10.get_net_revenue(), Decimal('9.90'))

        # Storico (< 2026-09-04): 5.00€ -> 1% = 0.05€ -> 4.95€ netto
        item_hist_5 = StockItem(
            name='Oggetto Storico 5',
            quantity=1,
            sale_price=Decimal('5.00'),
            payment_method=self.satispay,
            sold_at=datetime.date(2026, 9, 3),
        )
        self.assertEqual(item_hist_5.get_net_revenue(), Decimal('4.95'))

    def test_sumup_fees(self):
        import datetime
        from decimal import Decimal

        # 10.00€ SumUp -> 1.95% = 0.195 -> 0.20€ fee -> 9.80€ netto
        item_sumup = StockItem(
            name='Oggetto SumUp',
            quantity=1,
            sale_price=Decimal('10.00'),
            payment_method=self.sumup,
            sold_at=datetime.date(2026, 11, 30),
        )
        self.assertEqual(item_sumup.get_net_revenue(), Decimal('9.80'))


class CompletionModalPrefillTests(TestCase):
    def setUp(self):
        from django.contrib.auth.models import User
        self.user = User.objects.create_user('testuser_completion', 'test@example.com', 'pass123')
        self.client.force_login(self.user)

    def test_prefill_single_completed_object(self):
        wo = WorkOrder.objects.create(name='Castello Hogwarts', quantity=1, produced_quantity=0)
        PrintFile.objects.create(work_order=wo, name='Castello.gcode', status=PrintFile.Status.DONE)

        res = self.client.get(reverse('project_detail', args=[wo.id]))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.context['suggested_completion_qty'], 1)

        html = res.content.decode('utf-8')
        self.assertNotIn('value="1-0"', html)
        self.assertIn('value="1"', html)

    def test_prefill_partial_completed_with_produced(self):
        project = Project.objects.create(name='Set 5 Oggetti')
        part = ProjectPart.objects.create(project=project, name='Corpo', pieces_per_item=1)
        wo = WorkOrder.objects.create(project=project, name='Set 5 Oggetti', quantity=5, produced_quantity=1)
        PrintFile.objects.create(
            work_order=wo,
            project_part=part,
            name='Corpo.gcode',
            status=PrintFile.Status.DONE,
            produced_quantity=3,
            actual_quantity=3,
        )

        res = self.client.get(reverse('project_detail', args=[wo.id]))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(wo.completed_items, 3)
        self.assertEqual(res.context['suggested_completion_qty'], 2)

        html = res.content.decode('utf-8')
        self.assertNotIn('value="3-1"', html)
        self.assertIn('value="2"', html)

    def test_prefill_fallback_to_remaining_when_no_completed(self):
        wo = WorkOrder.objects.create(name='Ordine Incompleto', quantity=3, produced_quantity=0)
        PrintFile.objects.create(work_order=wo, name='Pezzo.gcode', status=PrintFile.Status.TODO)

        res = self.client.get(reverse('project_detail', args=[wo.id]))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(wo.completed_items, 0)
        self.assertEqual(res.context['suggested_completion_qty'], 3)

        html = res.content.decode('utf-8')
        self.assertIn('value="3"', html)


class TransferAccountingTests(TestCase):
    def setUp(self):
        from django.contrib.auth.models import User
        from decimal import Decimal
        self.user = User.objects.create_user('transfer_tester', 't@example.com', 'pass123')
        self.client.force_login(self.user)
        self.vinted = PaymentMethod.objects.create(name='Vinted', balance=Decimal('150.00'))
        self.sumup = PaymentMethod.objects.create(name='SumUp', balance=Decimal('200.00'))
        self.satispay = PaymentMethod.objects.create(name='Satispay Business', balance=Decimal('80.00'))

    def test_transfer_funds_creates_record_updates_balances_and_keeps_profit_unchanged(self):
        from decimal import Decimal
        from .models import Transfer

        today_str = timezone.now().date().strftime('%Y-%m-%d')
        res = self.client.post(reverse('transfer_funds'), {
            'source': self.vinted.id,
            'destination': self.sumup.id,
            'amount': '50,00',
            'transfer_date': today_str,
            'notes': 'Ritiro saldo Vinted',
        })
        self.assertEqual(res.status_code, 302)

        self.vinted.refresh_from_db()
        self.sumup.refresh_from_db()
        self.assertEqual(self.vinted.balance, Decimal('100.00'))
        self.assertEqual(self.sumup.balance, Decimal('250.00'))

        tr = Transfer.objects.get()
        self.assertEqual(tr.source, self.vinted)
        self.assertEqual(tr.destination, self.sumup)
        self.assertEqual(tr.amount, Decimal('50.00'))
        self.assertEqual(tr.notes, 'Ritiro saldo Vinted')

        dash = self.client.get(reverse('accounting_dashboard'))
        self.assertEqual(dash.status_code, 200)
        self.assertEqual(dash.context['total_income'], Decimal('0.00'))
        self.assertEqual(dash.context['total_expenses'], Decimal('0.00'))
        self.assertEqual(dash.context['profit'], Decimal('0.00'))
        self.assertEqual(dash.context['total_transfers'], Decimal('50.00'))
        self.assertEqual(dash.context['transfers_count'], 1)

    def test_transfer_funds_rejects_same_source_and_destination(self):
        from decimal import Decimal
        from .models import Transfer

        res = self.client.post(reverse('transfer_funds'), {
            'source': self.vinted.id,
            'destination': self.vinted.id,
            'amount': '25.00',
            'transfer_date': timezone.now().date().strftime('%Y-%m-%d'),
            'notes': 'Invalido',
        })
        self.assertEqual(res.status_code, 302)
        self.vinted.refresh_from_db()
        self.assertEqual(self.vinted.balance, Decimal('150.00'))
        self.assertEqual(Transfer.objects.count(), 0)

    def test_edit_transfer_updates_balances_including_account_swap(self):
        from decimal import Decimal
        from .models import Transfer

        # Crea trasferimento iniziale: Vinted -> SumUp 40.00 (saldi diventano 110 / 240)
        tr = Transfer.objects.create(
            source=self.vinted,
            destination=self.sumup,
            amount=Decimal('40.00'),
            transfer_date=timezone.now().date(),
            notes='Iniziale',
        )
        self.vinted.balance = Decimal('110.00')
        self.vinted.save()
        self.sumup.balance = Decimal('240.00')
        self.sumup.save()

        # Scambia origine/destinazione e cambia importo: SumUp -> Vinted 30.00
        # Storno vecchio: Vinted 150, SumUp 200. Nuovo: SumUp 170, Vinted 180.
        res = self.client.post(reverse('edit_transfer', args=[tr.id]), {
            'source': self.sumup.id,
            'destination': self.vinted.id,
            'amount': '30,00',
            'transfer_date': timezone.now().date().strftime('%Y-%m-%d'),
            'notes': 'Modificato',
        })
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()['status'], 'ok')

        self.vinted.refresh_from_db()
        self.sumup.refresh_from_db()
        tr.refresh_from_db()
        self.assertEqual(self.vinted.balance, Decimal('180.00'))
        self.assertEqual(self.sumup.balance, Decimal('170.00'))
        self.assertEqual(tr.amount, Decimal('30.00'))
        self.assertEqual(tr.notes, 'Modificato')

    def test_delete_transfer_reverts_balances(self):
        from decimal import Decimal
        from .models import Transfer

        tr = Transfer.objects.create(
            source=self.satispay,
            destination=self.sumup,
            amount=Decimal('25.00'),
            transfer_date=timezone.now().date(),
            notes='Da cancellare',
        )
        self.satispay.balance = Decimal('55.00')
        self.satispay.save()
        self.sumup.balance = Decimal('225.00')
        self.sumup.save()

        res = self.client.post(reverse('delete_transfer', args=[tr.id]))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()['status'], 'ok')

        self.satispay.refresh_from_db()
        self.sumup.refresh_from_db()
        self.assertEqual(self.satispay.balance, Decimal('80.00'))
        self.assertEqual(self.sumup.balance, Decimal('200.00'))
        self.assertEqual(Transfer.objects.count(), 0)

    def test_accounting_dashboard_filters_and_tabs(self):
        from decimal import Decimal
        from .models import Transfer

        today = timezone.now().date()
        StockItem.objects.create(
            name='Vendita Test',
            quantity=1,
            status='SOLD',
            sale_price=Decimal('20.00'),
            payment_method=self.vinted,
            sold_at=today,
        )
        Expense.objects.create(
            description='Spesa Test',
            amount=Decimal('10.00'),
            payment_method=self.sumup,
            expense_date=today,
        )
        Transfer.objects.create(
            source=self.vinted,
            destination=self.sumup,
            amount=Decimal('15.00'),
            transfer_date=today,
            notes='Prelievo Vinted',
        )

        # Tab default ('all')
        res_all = self.client.get(reverse('accounting_dashboard'))
        self.assertEqual(res_all.status_code, 200)
        self.assertEqual(res_all.context['active_tab'], 'all')
        self.assertEqual(res_all.context['income_count'], 1)
        self.assertEqual(res_all.context['expenses_count'], 1)
        self.assertEqual(res_all.context['transfers_count'], 1)
        self.assertEqual(res_all.context['all_movements_count'], 3)
        self.assertEqual(len(res_all.context['all_movements']), 3)

        # Filtro per Vinted -> mostra trasferimento in uscita
        res_vinted = self.client.get(reverse('accounting_dashboard'), {'payment_method': self.vinted.id})
        self.assertEqual(res_vinted.status_code, 200)
        self.assertEqual(res_vinted.context['income_count'], 1)
        self.assertEqual(res_vinted.context['expenses_count'], 0)
        self.assertEqual(res_vinted.context['transfers_count'], 1)
        transfer_movs = [m for m in res_vinted.context['all_movements'] if m['type'] == 'transfer']
        self.assertEqual(len(transfer_movs), 1)
        self.assertEqual(transfer_movs[0]['direction'], 'transfer_out')

        # Filtro per SumUp -> mostra trasferimento in entrata
        res_sumup = self.client.get(reverse('accounting_dashboard'), {'payment_method': self.sumup.id})
        self.assertEqual(res_sumup.status_code, 200)
        self.assertEqual(res_sumup.context['income_count'], 0)
        self.assertEqual(res_sumup.context['expenses_count'], 1)
        self.assertEqual(res_sumup.context['transfers_count'], 1)
        transfer_movs_sumup = [m for m in res_sumup.context['all_movements'] if m['type'] == 'transfer']
        self.assertEqual(len(transfer_movs_sumup), 1)
        self.assertEqual(transfer_movs_sumup[0]['direction'], 'transfer_in')

        # Altri tab
        for tab in ('income', 'expenses', 'transfers'):
            r = self.client.get(reverse('accounting_dashboard'), {'tab': tab})
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.context['active_tab'], tab)
            self.assertIsNone(r.context['all_movements'])


class AccountingYearFilterTests(TestCase):
    def setUp(self):
        from django.contrib.auth.models import User
        from decimal import Decimal
        self.user = User.objects.create_user('year_tester', 'y@example.com', 'pass123')
        self.client.force_login(self.user)
        self.pm = PaymentMethod.objects.create(name='Contanti', balance=Decimal('100.00'))
        self.cat = ExpenseCategory.objects.create(name='Attrezzatura')

    def test_get_distinct_years_for_date_excludes_empty_gap_years(self):
        import datetime
        from decimal import Decimal
        from .utils import get_distinct_years_for_date

        Expense.objects.create(description='Storica 1990', amount=Decimal('10.00'), expense_date=datetime.date(1990, 5, 1))
        Expense.objects.create(description='Stampante 2021', amount=Decimal('500.00'), expense_date=datetime.date(2021, 4, 8))
        Expense.objects.create(description='Bobina 2026', amount=Decimal('20.00'), expense_date=datetime.date(2026, 2, 10))
        StockItem.objects.create(name='Senza data', quantity=1, status='SOLD', sold_at=None)

        self.assertEqual(
            get_distinct_years_for_date(Expense.objects.all(), 'expense_date'),
            [2026, 2021, 1990],
        )
        self.assertEqual(
            get_distinct_years_for_date(StockItem.objects.filter(status='SOLD'), 'sold_at'),
            [],
        )

    def test_get_distinct_years_for_datetime_excludes_gaps_and_handles_tz_boundary(self):
        import datetime
        from .utils import get_distinct_years_for_datetime

        wo = WorkOrder.objects.create(name='WO DateTime Years')
        # 2025-12-31 23:30 UTC == 2026-01-01 00:30 CET (Europe/Rome)
        boundary_dt = datetime.datetime(2025, 12, 31, 23, 30, tzinfo=datetime.timezone.utc)
        old_dt = datetime.datetime(2021, 6, 15, 12, 0, tzinfo=datetime.timezone.utc)
        PrintFile.objects.create(work_order=wo, name='Boundary', created_at=boundary_dt)
        PrintFile.objects.create(work_order=wo, name='Old', created_at=old_dt)

        self.assertEqual(
            get_distinct_years_for_datetime(PrintFile.objects.all(), 'created_at'),
            [2026, 2021],
        )

    def test_accounting_dashboard_real_years_all_totals_and_quick_pills(self):
        import datetime
        from decimal import Decimal
        from urllib.parse import parse_qs

        current_year = timezone.now().year
        Expense.objects.create(
            description='Stampante 2021',
            amount=Decimal('800.00'),
            category=self.cat,
            payment_method=self.pm,
            expense_date=datetime.date(2021, 4, 8),
        )
        Expense.objects.create(
            description='Filamento 2025',
            amount=Decimal('50.00'),
            category=self.cat,
            payment_method=self.pm,
            expense_date=datetime.date(2025, 7, 15),
        )
        Expense.objects.create(
            description='Spesa 2026',
            amount=Decimal('25.00'),
            category=self.cat,
            payment_method=self.pm,
            expense_date=datetime.date(2026, 3, 10),
        )
        StockItem.objects.create(
            name='Vendita 2025',
            quantity=1,
            status='SOLD',
            sale_price=Decimal('100.00'),
            payment_method=self.pm,
            sold_at=datetime.date(2025, 6, 17),
        )
        StockItem.objects.create(
            name='Vendita 2026',
            quantity=1,
            status='SOLD',
            sale_price=Decimal('200.00'),
            payment_method=self.pm,
            sold_at=datetime.date(2026, 4, 10),
        )

        # Default: current_year
        res_default = self.client.get(reverse('accounting_dashboard'))
        self.assertEqual(res_default.status_code, 200)
        expected_years = sorted({2026, 2025, 2021, current_year}, reverse=True)
        self.assertEqual(res_default.context['available_years'], expected_years)
        for missing_year in (2022, 2023, 2024, 1990):
            self.assertNotIn(missing_year, res_default.context['available_years'])
        self.assertEqual(res_default.context['year_filter'], str(current_year))
        self.assertEqual(res_default.context['year_period_label'], str(current_year))

        # ?year=all: totals across 2021 + 2025 + 2026
        res_all = self.client.get(reverse('accounting_dashboard'), {'year': 'all'})
        self.assertEqual(res_all.status_code, 200)
        self.assertEqual(res_all.context['year_filter'], 'all')
        self.assertEqual(res_all.context['year_period_label'], 'Tutti gli anni')
        self.assertEqual(res_all.context['total_income'], Decimal('300.00'))
        self.assertEqual(res_all.context['total_expenses'], Decimal('875.00'))
        self.assertEqual(res_all.context['profit'], Decimal('-575.00'))
        self.assertContains(res_all, 'ENTRATE TOTALI (Tutti gli anni)')
        self.assertContains(res_all, 'USCITE TOTALI (Tutti gli anni)')
        self.assertContains(res_all, 'PROFITTO NETTO (Tutti gli anni)')
        self.assertContains(res_all, '<option value="all" selected>Tutti</option>', html=True)
        all_opt = next(opt for opt in res_all.context['year_quick_options'] if opt['value'] == 'all')
        self.assertTrue(all_opt['is_active'])

        # Quick year links preserve filters and strip pagination params
        res_filtered = self.client.get(
            reverse('accounting_dashboard'),
            {
                'payment_method': str(self.pm.id),
                'category': str(self.cat.id),
                'q': 'Spesa',
                'tab': 'expenses',
                'expense_page': '2',
                'all_page': '3',
                'year': '2026',
            },
        )
        self.assertEqual(res_filtered.status_code, 200)
        all_opt_filtered = next(opt for opt in res_filtered.context['year_quick_options'] if opt['value'] == 'all')
        qs_dict = parse_qs(all_opt_filtered['qs'])
        self.assertEqual(qs_dict.get('year'), ['all'])
        self.assertEqual(qs_dict.get('payment_method'), [str(self.pm.id)])
        self.assertEqual(qs_dict.get('category'), [str(self.cat.id)])
        self.assertEqual(qs_dict.get('q'), ['Spesa'])
        self.assertEqual(qs_dict.get('tab'), ['expenses'])
        for page_param in ('all_page', 'income_page', 'expense_page', 'transfer_page'):
            self.assertNotIn(page_param, qs_dict)

        # Invalid year values safely fall back to 'all'
        for invalid in ('abc', '99999', '0'):
            res_invalid = self.client.get(reverse('accounting_dashboard'), {'year': invalid})
            self.assertEqual(res_invalid.status_code, 200)
            self.assertEqual(res_invalid.context['year_filter'], 'all')
            self.assertEqual(res_invalid.context['total_income'], Decimal('300.00'))
            self.assertEqual(res_invalid.context['total_expenses'], Decimal('875.00'))


class QuoteNotesTests(TestCase):
    def setUp(self):
        from django.contrib.auth.models import User
        self.user = User.objects.create_user(username='quotetester', password='password')
        self.client.force_login(self.user)
        self.filament = Filament.objects.create(
            material='PLA', color_code='01', brand='Bambu', color_name='Nero', color_hex='#000000'
        )
        self.spool = Spool.objects.create(
            filament=self.filament, initial_weight_g=1000, cost=20.00, is_active=True
        )

    def test_quote_page_renders_notes_textarea(self):
        res = self.client.get(reverse('quote_calculator'))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'id="quoteNotes"')

    def test_save_and_load_quote_persists_notes(self):
        import json
        from .models import Quote

        payload = {
            'name': 'Preventivo Scatola',
            'total_cost': 12.50,
            'details': {
                'name': 'Preventivo Scatola',
                'quantity': 2,
                'days': 0,
                'hours': 3,
                'minutes': 30,
                'labor': 5,
                'total_cost': 12.50,
                'suggested_price': 35.00,
                'notes': 'Usare infill 20% e supporto ad albero',
                'materials': [{'filament_id': str(self.filament.id), 'grams': '50'}],
            },
        }
        res = self.client.post(
            reverse('save_quote'),
            data=json.dumps(payload),
            content_type='application/json',
        )
        self.assertEqual(res.status_code, 200)

        quote = Quote.objects.get(name='Preventivo Scatola')
        self.assertEqual(quote.details.get('notes'), 'Usare infill 20% e supporto ad albero')

        res_details = self.client.get(reverse('get_quote_details', args=[quote.id]))
        self.assertEqual(res_details.status_code, 200)
        self.assertEqual(
            res_details.json()['details']['notes'],
            'Usare infill 20% e supporto ad albero',
        )

    def test_create_project_from_quote_copies_notes_and_handles_days(self):
        import json

        # 1. Con note e giorni > 0
        payload_with_notes = {
            'name': 'Ordine da Preventivo Note',
            'quantity': 2,
            'days': 1,
            'hours': 0,
            'minutes': 0,
            'notes': 'Cliente Mario - consegna urgente con finitura opaca',
            'materials': [{'filament_id': self.filament.id, 'grams': '40'}],
        }
        res = self.client.post(
            reverse('create_project_from_quote'),
            data=json.dumps(payload_with_notes),
            content_type='application/json',
        )
        self.assertEqual(res.status_code, 200)
        wo = WorkOrder.objects.get(name='Ordine da Preventivo Note')
        self.assertIn('Cliente Mario - consegna urgente con finitura opaca', wo.notes)
        self.assertIn('Creato da preventivo in data', wo.notes)

        pf = PrintFile.objects.get(work_order=wo)
        self.assertEqual(pf.print_time_seconds, 86400 * 2)

        # 2. Senza note -> usa la nota di default senza righe vuote in testa
        payload_no_notes = {
            'name': 'Ordine da Preventivo Vuoto',
            'quantity': 1,
            'days': 0,
            'hours': 1,
            'minutes': 30,
            'notes': '   ',
            'materials': [{'filament_id': self.filament.id, 'grams': '20'}],
        }
        res2 = self.client.post(
            reverse('create_project_from_quote'),
            data=json.dumps(payload_no_notes),
            content_type='application/json',
        )
        self.assertEqual(res2.status_code, 200)
        wo2 = WorkOrder.objects.get(name='Ordine da Preventivo Vuoto')
        self.assertTrue(wo2.notes.startswith('Creato da preventivo in data'))

    def test_quote_raw_materials_api_persistence_and_order_creation(self):
        import json
        from decimal import Decimal
        from .models import Quote, RawMaterial, RawMaterialPurchase, WorkOrderRawMaterial

        rm_magnet = RawMaterial.objects.create(name='Magnete 6x3')
        RawMaterialPurchase.objects.create(raw_material=rm_magnet, quantity=20, cost=Decimal('10.00'))
        rm_ring = RawMaterial.objects.create(name='Anello Portachiavi')
        RawMaterialPurchase.objects.create(raw_material=rm_ring, quantity=10, cost=Decimal('2.00'))

        # 1. Pagina preventivi contiene la sezione e il template materie prime
        res_page = self.client.get(reverse('quote_calculator'))
        self.assertEqual(res_page.status_code, 200)
        self.assertContains(res_page, 'id="raw-materials-container"')
        self.assertContains(res_page, 'id="add-raw-material-btn"')
        self.assertContains(res_page, 'id="raw-material-row-template"')

        # 2. /api/costs/ espone le materie prime con costo medio e disponibilità
        res_costs = self.client.get(reverse('api_get_costs'))
        self.assertEqual(res_costs.status_code, 200)
        costs_rms = {r['id']: r for r in res_costs.json()['raw_materials']}
        self.assertIn(rm_magnet.id, costs_rms)
        self.assertAlmostEqual(costs_rms[rm_magnet.id]['average_unit_cost'], 0.50, places=2)
        self.assertEqual(costs_rms[rm_magnet.id]['available_quantity'], 20)

        # 3. Salvataggio e caricamento preventivo con materie prime
        quote_payload = {
            'name': 'Preventivo Calamite',
            'total_cost': 5.00,
            'details': {
                'name': 'Preventivo Calamite',
                'quantity': 2,
                'days': 0,
                'hours': 1,
                'minutes': 0,
                'labor': 0,
                'total_cost': 5.00,
                'suggested_price': 15.00,
                'notes': 'Incollare i magneti',
                'materials': [{'filament_id': str(self.filament.id), 'grams': '30'}],
                'raw_materials': [{'raw_material_id': str(rm_magnet.id), 'quantity': 2}],
            },
        }
        res_save = self.client.post(
            reverse('save_quote'),
            data=json.dumps(quote_payload),
            content_type='application/json',
        )
        self.assertEqual(res_save.status_code, 200)
        quote = Quote.objects.get(name='Preventivo Calamite')
        res_det = self.client.get(reverse('get_quote_details', args=[quote.id]))
        self.assertEqual(res_det.status_code, 200)
        self.assertEqual(
            res_det.json()['details']['raw_materials'],
            [{'raw_material_id': str(rm_magnet.id), 'quantity': 2}],
        )

        # 4. Creazione ordine copia e moltiplica le materie prime (e unisce righe duplicate)
        create_payload = {
            'name': 'Ordine Calamite',
            'quantity': 3,
            'days': 0,
            'hours': 2,
            'minutes': 0,
            'materials': [{'filament_id': self.filament.id, 'grams': '25'}],
            'raw_materials': [
                {'raw_material_id': rm_magnet.id, 'quantity': 1},
                {'raw_material_id': rm_magnet.id, 'quantity': 1},
                {'raw_material_id': rm_ring.id, 'quantity': 1},
            ],
        }
        res_create = self.client.post(
            reverse('create_project_from_quote'),
            data=json.dumps(create_payload),
            content_type='application/json',
        )
        self.assertEqual(res_create.status_code, 200)
        wo = WorkOrder.objects.get(name='Ordine Calamite')
        wo_rms = {
            worm.raw_material_id: worm.quantity
            for worm in WorkOrderRawMaterial.objects.filter(work_order=wo)
        }
        self.assertEqual(wo_rms, {rm_magnet.id: 6, rm_ring.id: 3})

        # 5. Materia prima inesistente -> HTTP 400 e nessun ordine orfano creato
        wo_count_before = WorkOrder.objects.count()
        bad_payload = {
            'name': 'Ordine Fallito MP',
            'quantity': 1,
            'hours': 1,
            'materials': [{'filament_id': self.filament.id, 'grams': '10'}],
            'raw_materials': [{'raw_material_id': 999999, 'quantity': 1}],
        }
        res_bad = self.client.post(
            reverse('create_project_from_quote'),
            data=json.dumps(bad_payload),
            content_type='application/json',
        )
        self.assertEqual(res_bad.status_code, 400)
        self.assertEqual(WorkOrder.objects.count(), wo_count_before)


class NozzleTests(TestCase):
    def setUp(self):
        from django.contrib.auth.models import User
        from .models import Plate
        self.user = User.objects.create_user(username='nozzletester', password='password')
        self.client.force_login(self.user)
        self.printer_default = Printer.objects.create(name='U1', power_consumption=150)
        self.printer_mini = Printer.objects.create(
            name='Bambu mini', power_consumption=120, available_nozzles='0.4, 0.2'
        )
        self.plate_smooth = Plate.objects.create(name='Liscio', printer=self.printer_mini)
        self.filament = Filament.objects.create(
            material='PLA', color_code='099', brand='ESU-M', color_name='Bianco matte', color_hex='#FFFFFF'
        )
        self.spool = Spool.objects.create(
            filament=self.filament, initial_weight_g=1000, cost=20.00, is_active=True
        )

    def test_printer_available_nozzles_and_form_validation(self):
        from .forms import PrinterForm

        self.assertEqual(self.printer_default.available_nozzles, '0.4')
        self.assertEqual(self.printer_default.get_nozzles_list(), ['0.4'])
        self.assertEqual(self.printer_mini.get_nozzles_list(), ['0.4', '0.2'])

        form_ok = PrinterForm({
            'name': 'A1 Mini',
            'power_consumption': 120,
            'available_nozzles': '0.4mm; 0.2mm, 0.4',
        })
        self.assertTrue(form_ok.is_valid(), form_ok.errors)
        self.assertEqual(form_ok.cleaned_data['available_nozzles'], '0.4, 0.2')

        form_bad = PrinterForm({
            'name': 'Bad',
            'power_consumption': 120,
            'available_nozzles': 'abc',
        })
        self.assertFalse(form_bad.is_valid())
        self.assertIn('available_nozzles', form_bad.errors)

    def test_ajax_load_nozzles(self):
        res_def = self.client.get(reverse('ajax_load_nozzles'), {'printer_id': self.printer_default.id})
        self.assertEqual(res_def.status_code, 200)
        self.assertEqual(res_def.json()['nozzles'], ['0.4'])

        res_mini = self.client.get(reverse('ajax_load_nozzles'), {'printer_id': self.printer_mini.id})
        self.assertEqual(res_mini.status_code, 200)
        self.assertEqual(res_mini.json()['nozzles'], ['0.4', '0.2'])

    def test_print_file_nozzle_save_edit_clone_and_template(self):
        import json
        from .models import MasterPrintFile, MasterFilamentUsage

        wo = WorkOrder.objects.create(name='Litofania', status=WorkOrder.Status.TODO)
        res_add = self.client.post(
            reverse('add_print_file'),
            {
                'work_order': wo.id,
                'name': 'Litofan Nonna',
                'printer': self.printer_mini.id,
                'plate': self.plate_smooth.id,
                'nozzle': '0.2',
                'print_time_days': '0',
                'print_time_hours': '2',
                'print_time_minutes': '0',
                'produced_quantity': '1',
                'filament_data': json.dumps([{'spool_id': self.spool.id, 'grams': '58.8'}]),
            },
        )
        self.assertEqual(res_add.status_code, 200)
        pf = PrintFile.objects.get(work_order=wo, name='Litofan Nonna')
        self.assertEqual(pf.nozzle, '0.2')

        res_details = self.client.get(reverse('get_print_file_details', args=[pf.id]))
        self.assertEqual(res_details.status_code, 200)
        self.assertEqual(res_details.json()['nozzle'], '0.2')

        res_clone = self.client.post(
            reverse('clone_print_file'),
            data=json.dumps({'file_id': pf.id, 'count': 1}),
            content_type='application/json',
        )
        self.assertEqual(res_clone.status_code, 200)
        cloned = PrintFile.objects.exclude(id=pf.id).get(work_order=wo)
        self.assertEqual(cloned.nozzle, '0.2')

        master = Project.objects.create(name='Master Nozzle')
        mpf = MasterPrintFile.objects.create(
            project=master,
            name='Template 0.2',
            printer=self.printer_mini,
            plate=self.plate_smooth,
            nozzle='0.2',
            estimated_time_seconds=1800,
        )
        MasterFilamentUsage.objects.create(master_print_file=mpf, filament=self.filament, grams_used=15)
        wo_from_tpl = master.create_work_order(quantity=1)
        self.assertEqual(wo_from_tpl.print_files.get().nozzle, '0.2')

    def test_print_queue_renders_nozzle_next_to_plate(self):
        wo = WorkOrder.objects.create(name='Litofania Nonna Ike', status=WorkOrder.Status.PRINTING)
        PrintFile.objects.create(
            work_order=wo,
            name='Litofan 02 Printing',
            printer=self.printer_mini,
            plate=self.plate_smooth,
            nozzle='0.2',
            status=PrintFile.Status.PRINTING,
        )
        PrintFile.objects.create(
            work_order=wo,
            name='Litofan 04 Queued',
            printer=self.printer_mini,
            plate=self.plate_smooth,
            nozzle='0.4',
            status=PrintFile.Status.TODO,
        )
        res = self.client.get(reverse('print_queue_board'))
        self.assertEqual(res.status_code, 200)
        html = res.content.decode('utf-8')
        self.assertIn('Piatto: Liscio', html)
        self.assertIn('Nozzle: 0.2mm', html)
        self.assertIn('Nozzle: 0.4mm', html)








