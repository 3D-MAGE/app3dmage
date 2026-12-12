import datetime
import math
from django.db import models
from django.db.models import Sum, F, Case, When, IntegerField, Value
from django.utils import timezone
from django.conf import settings
from django.core.cache import cache
from decimal import Decimal, ROUND_HALF_UP
from .managers import WorkOrderManager, RawMaterialManager, SpoolManager

GLOBAL_SETTING_CACHE_PREFIX = 'global_setting:'
APP_VERSION_CACHE_KEY = 'app_global_version'


def get_global_setting(key, default):
    """Return a GlobalSetting Decimal value cached in RAM for 5 minutes."""
    cache_key = f'{GLOBAL_SETTING_CACHE_PREFIX}{key}'
    cached = cache.get(cache_key)
    if cached is not None:
        return cached
    setting, _ = GlobalSetting.objects.get_or_create(
        key=key,
        defaults={'value': default}
    )
    cache.set(cache_key, setting.value, 300)
    return setting.value


def get_app_version():
    """Returns the current app version string safely (cached in RAM)."""
    cached = cache.get(APP_VERSION_CACHE_KEY)
    if cached is not None:
        return cached
    try:
        setting, _ = GlobalSetting.objects.get_or_create(
            key='app_last_updated',
            defaults={'value': Decimal('1.0000')}
        )
        if setting.value is None or str(setting.value).strip() == '':
            setting.value = Decimal('1.0000')
            setting.save(update_fields=['value'])
        version_str = str(setting.value)
        cache.set(APP_VERSION_CACHE_KEY, version_str, 60)
        return version_str
    except Exception:
        return '1.0000'


def bump_global_version():
    """Update global version counter to signal HTMX clients to refresh."""
    try:
        setting, _ = GlobalSetting.objects.get_or_create(
            key='app_last_updated',
            defaults={'value': Decimal('1.0000')}
        )
        current = int(setting.value or 1)
        next_val = Decimal((current + 1) % 900000 + 1)
        GlobalSetting.objects.filter(key='app_last_updated').update(value=next_val)
        version_str = str(next_val)
        cache.delete(f'{GLOBAL_SETTING_CACHE_PREFIX}app_last_updated')
        cache.set(APP_VERSION_CACHE_KEY, version_str, 60)
        return version_str
    except Exception:
        try:
            GlobalSetting.objects.filter(key='app_last_updated').delete()
            GlobalSetting.objects.create(key='app_last_updated', value=Decimal('2.0000'))
            cache.set(APP_VERSION_CACHE_KEY, '2.0000', 60)
            return '2.0000'
        except Exception:
            return '1.0000'


# Modello per le Categorie dei progetti
class Category(models.Model):
    name = models.CharField(max_length=100, unique=True, verbose_name="Nome Categoria")

    def __str__(self):
        return self.name

    class Meta:
        verbose_name = "Categoria"
        verbose_name_plural = "Categorie"

# Modello per le Stampanti
class Printer(models.Model):
    name = models.CharField(max_length=100, verbose_name="Nome Stampante")
    model = models.CharField(max_length=100, blank=True, verbose_name="Modello")
    power_consumption = models.PositiveIntegerField(
        default=150,
        help_text="Consumo medio in Watt della stampante durante la stampa."
    )
    # NUOVO CAMPO: Data dell'ultimo reset del contatore di manutenzione
    last_maintenance_reset = models.DateTimeField(default=timezone.now, verbose_name="Ultimo Reset Manutenzione")
    tag = models.CharField(max_length=10, blank=True, null=True, verbose_name="Tag Stampante (es. MK, A1)")
    available_nozzles = models.CharField(
        max_length=100,
        default='0.4',
        verbose_name="Nozzle Disponibili (mm)",
        help_text="Diametri separati da virgola, es: 0.4 oppure 0.4, 0.2",
    )

    def get_nozzles_list(self):
        raw = (self.available_nozzles or '').replace(';', ',')
        result = []
        for part in raw.split(','):
            token = part.strip().lower().replace('mm', '').replace(',', '.').strip()
            if token and token not in result:
                result.append(token)
        return result or ['0.4']


    def __str__(self):
        return self.name

    class Meta:
        verbose_name = "Stampante"
        verbose_name_plural = "Stampanti"

# Modello per i Piatti di stampa, collegati a una stampante
class Plate(models.Model):
    name = models.CharField(max_length=100, verbose_name="Nome Piatto")
    printer = models.ForeignKey(Printer, on_delete=models.CASCADE, related_name="plates", verbose_name="Stampante")

    def __str__(self):
        return f"{self.printer.name} - {self.name}"

    class Meta:
        verbose_name = "Piatto"
        verbose_name_plural = "Piatti"

# Modello per i Tipi di Filamento

class FilamentUsage(models.Model):
    print_file = models.ForeignKey('PrintFile', on_delete=models.CASCADE, related_name='filament_usages')
    spool = models.ForeignKey('Spool', on_delete=models.CASCADE, related_name='usages')

    grams_used = models.DecimalField(
        max_digits=7,
        decimal_places=2,
        default=0.00,
        verbose_name="Grammi Usati"
    )

    def __str__(self):
        return f"{self.grams_used}g di {self.spool.filament} per {self.print_file.name}"


class Filament(models.Model):
    MATERIAL_CHOICES = [
        ('PLA', 'PLA'), ('PETG', 'PETG'), ('ABS', 'ABS'), ('TPU', 'TPU'), ('ASA', 'ASA'),
    ]

    material = models.CharField(max_length=10, choices=MATERIAL_CHOICES, verbose_name="Materiale")
    color_code = models.CharField(max_length=3, verbose_name="Codice Colore")
    brand = models.CharField(max_length=50, verbose_name="Marca")
    color_hex = models.CharField(max_length=7, default="#FFFFFF", verbose_name="Codice Colore HEX")
    color_name = models.CharField(max_length=100, blank=True, verbose_name="Nome Colore")
    nozzle_temp = models.PositiveIntegerField(default=215, verbose_name="Temperatura Ugello (°C)")
    bed_temp = models.PositiveIntegerField(default=60, verbose_name="Temperatura Piatto (°C)")
    volumetric_speed = models.PositiveIntegerField(default=15, verbose_name="Velocità Volumetrica (mm³/s)")
    notes = models.TextField(blank=True, verbose_name="Note")

    @property
    def total_initial_weight(self):
        return self.spools.aggregate(total=models.Sum('initial_weight_g'))['total'] or 0

    @property
    def total_used_weight(self):
        return FilamentUsage.objects.filter(
            spool__filament=self,
            print_file__status__in=['DONE', 'FAILED']
        ).aggregate(total=models.Sum('grams_used'))['total'] or 0

    @property
    def remaining_weight(self):
        return self.total_initial_weight - self.total_used_weight

    def has_active_spools(self):
        return self.spools.filter(is_active=True).exists()

    def find_alternative(self):
        """Trova un filamento alternativo con lo stesso materiale e codice colore, ma marca diversa, che abbia bobine attive."""
        return Filament.objects.filter(
            material=self.material,
            color_code=self.color_code
        ).exclude(id=self.id).filter(
            spools__is_active=True
        ).distinct().first()

    def __str__(self):
        return f"{self.material}-{self.color_code}-{self.brand}"

    class Meta:
        verbose_name = "Filamento"
        verbose_name_plural = "Filamenti"
        ordering = ['material', 'brand', 'color_code']


class Spool(models.Model):
    filament = models.ForeignKey(Filament, on_delete=models.CASCADE, related_name="spools", verbose_name="Filamento")
    identifier = models.CharField(max_length=2, blank=True, verbose_name="Identificatore")
    initial_weight_g = models.PositiveIntegerField(default=1000, verbose_name="Peso Iniziale (g)")
    weight_adjustment = models.DecimalField(max_digits=7, decimal_places=2, default=0.00, verbose_name="Aggiustamento Manuale (g)")
    cost = models.DecimalField(max_digits=8, decimal_places=2, verbose_name="Costo (€)")
    purchase_date = models.DateField(default=timezone.now, verbose_name="Data Acquisto")
    purchase_link = models.URLField(max_length=512, blank=True, null=True, verbose_name="Link Acquisto")
    is_active = models.BooleanField(default=True, verbose_name="Attiva", db_index=True)

    objects = SpoolManager()

    @property
    def remaining_weight(self):
        """Peso (g) basato sulle stampe completate (DONE/FAILED)."""
        if hasattr(self, 'annotated_used_weight'):
            used = Decimal(str(self.annotated_used_weight or '0.00'))
        else:
            used = self.usages.filter(print_file__status__in=['DONE', 'FAILED']).aggregate(total=Sum('grams_used'))['total'] or Decimal('0.00')
        return (Decimal(self.initial_weight_g) + Decimal(str(self.weight_adjustment))) - used

    @property
    def pending_weight(self):
        """Peso (g) impegnato per stampe in coda (TODO/PRINTING)."""
        if hasattr(self, 'annotated_pending_weight'):
            return Decimal(str(self.annotated_pending_weight or '0.00'))
        return self.usages.filter(
            print_file__status__in=['TODO', 'PRINTING'],
            print_file__work_order__status__in=['TODO', 'PRINTING'],
        ).aggregate(total=Sum('grams_used'))['total'] or Decimal('0.00')

    @property
    def available_weight(self):
        """Peso (g) realmente disponibile (rimanente - impegnato)."""
        return max(Decimal('0.00'), self.remaining_weight - self.pending_weight)

    # MODIFICA: Logica di assegnazione automatica lettera (A, B, C...)
    def save(self, *args, **kwargs):
        if not self.identifier:
            # Conta quante bobine esistono già per questo filamento
            existing_count = Spool.objects.filter(filament=self.filament).count()
            # Genera la lettera: 0->A, 1->B, 2->C, etc. (65 è il codice ASCII per 'A')
            # Nota: questo sistema semplice funziona fino alla Z.
            self.identifier = chr(65 + existing_count)
        super().save(*args, **kwargs)

    def __str__(self):
        weight_kg = self.initial_weight_g / 1000
        weight_str = f"{int(weight_kg) if weight_kg.is_integer() else weight_kg}Kg"

        # Usa l'identificatore salvato, oppure "A" di default se per qualche motivo è vuoto
        id_display = self.identifier if self.identifier else "A"

        # NUOVO FORMATO: Colore - Data Identificatore - Peso
        # Es: Nero - 05/25 B - 1Kg
        return f"{self.filament.color_name} - {self.purchase_date.strftime('%m/%y')} {id_display} - {weight_str}"

    class Meta:
        verbose_name = "Bobina"
        verbose_name_plural = "Bobine"
        ordering = ['purchase_date', 'identifier']
        indexes = [
            models.Index(fields=['filament', 'is_active'], name='spool_fil_active_idx'),
        ]

def select_best_spool_for_filament(filament_id, grams_used, spools_cache):
    """
    Seleziona la bobina attiva ottimale per il filamento usando le annotazioni SQL
    e aggiorna la disponibilità in memoria per evitare query N+1 nei cicli di creazione.
    """
    if filament_id not in spools_cache:
        spools_cache[filament_id] = [
            [s, s.available_weight]
            for s in Spool.objects.filter(filament_id=filament_id, is_active=True).with_weights()
        ]

    entries = spools_cache[filament_id]
    if not entries:
        return None

    needed = Decimal(str(grams_used or 0))
    suitable = [entry for entry in entries if entry[1] >= needed]
    if suitable:
        chosen = min(suitable, key=lambda entry: entry[1])
    else:
        chosen = max(entries, key=lambda entry: entry[1])

    chosen[1] = max(Decimal('0.00'), chosen[1] - needed)
    return chosen[0]


# Modello per i Progetti Master (Ricettario)
class Project(models.Model):
    name = models.CharField(max_length=200, verbose_name="Nome Progetto")
    category = models.ForeignKey(Category, on_delete=models.SET_NULL, null=True, blank=True, verbose_name="Categoria")
    base_quantity = models.PositiveIntegerField(default=1, verbose_name="Quantità Base")
    preview_image = models.ImageField(upload_to='project_previews/', null=True, blank=True, verbose_name="Immagine Anteprima")
    suggested_selling_price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, verbose_name="Prezzo di Vendita Suggerito")
    dimensions = models.CharField(max_length=100, null=True, blank=True, verbose_name="Dimensioni")
    notes = models.TextField(blank=True, verbose_name="Annotazioni Master")
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True) # Per "Ultima modifica"
    
    def create_work_order(self, quantity=1, priority='MEDIUM', status='TODO', notes=''):
        """
        Clona questo progetto Master in un nuovo Ordine di Lavoro (WorkOrder),
        creando ricorsivamente tutti i PrintFile e i FilamentUsage associati.
        """
        import math
        # I modelli sono definiti nello stesso file e saranno disponibili a runtime.
        # Definiamo i riferimenti locali se necessario o usiamoli direttamente.
        
        # 1. Crea il WorkOrder
        new_wo = WorkOrder.objects.create(
            name=self.name,
            category=self.category,
            quantity=quantity,
            project=self,
            priority=priority,
            status=status,
            notes=notes or self.notes
        )
        
        spools_cache = {}
        master_files = (
            self.master_print_files.select_related('plate')
            .prefetch_related('project_parts', 'filament_usages__filament')
        )

        # 2. Crea i PrintFile basandosi sui file Master
        for mpf in master_files:
            # Otteniamo le parti a cui appartiene il file (o una lista con None se non ne ha)
            file_parts = list(mpf.project_parts.all())
            if not file_parts:
                file_parts = [None]

            for part in file_parts:
                # Calcolo Moltiplicatore per il file (quanti set di pezzi servono)
                # Per semplicità nel re-print rapido assumiamo 1 set se non diversamente specificato
                file_multiplier = 1 # In create_from_template era math.ceil(batch_qty / mpf.produced_quantity)

                for i in range(file_multiplier):
                    multiplier_suffix = f" ({i+1})" if file_multiplier > 1 else ""
                    pf_name = f"{mpf.name}{multiplier_suffix}"

                    pf = PrintFile.objects.create(
                        work_order=new_wo,
                        master_print_file=mpf,
                        project_part=part,
                        name=pf_name,
                        print_time_seconds=mpf.estimated_time_seconds,
                        printer_id=mpf.printer_id,
                        plate=mpf.plate,
                        nozzle=mpf.nozzle or '0.4',
                        produced_quantity=mpf.produced_quantity,
                        status=PrintFile.Status.TODO
                    )

                    # 3. Crea FilamentUsage
                    for master_usage in mpf.filament_usages.all():
                        spool = select_best_spool_for_filament(
                            master_usage.filament_id,
                            master_usage.grams_used,
                            spools_cache,
                        )

                        if spool:
                            FilamentUsage.objects.create(
                                print_file=pf,
                                spool=spool,
                                grams_used=master_usage.grams_used
                            )

        # Copia le materie prime del Progetto Master all'Ordine di Lavoro
        for pm_rm in self.raw_materials.select_related('raw_material'):
            WorkOrderRawMaterial.objects.create(
                work_order=new_wo,
                raw_material=pm_rm.raw_material,
                quantity=pm_rm.quantity * quantity
            )
            
        return new_wo

    def __str__(self):
        return self.name

    class Meta:
        verbose_name = "Progetto (Master)"
        verbose_name_plural = "Progetti (Master)"

# Modello per gli Output previsti di un progetto
class ProjectOutput(models.Model):
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="outputs", verbose_name="Progetto Master")
    name = models.CharField(max_length=200, verbose_name="Nome Output")
    quantity = models.PositiveIntegerField(default=1, verbose_name="Quantità Base")
    # Facoltativo: un codice o suffisso per l'ID personalizzato
    code_suffix = models.CharField(max_length=5, blank=True, null=True, verbose_name="Suffisso Codice")

    def __str__(self):
        return f"{self.project.name} - {self.name} (x{self.quantity})"

    class Meta:
        verbose_name = "Output Progetto"
        verbose_name_plural = "Output Progetti"

# Modello per le Parti di un Progetto Master
class ProjectPart(models.Model):
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="parts", verbose_name="Progetto Master")
    name = models.CharField(max_length=100, verbose_name="Nome Parte")
    pieces_per_item = models.PositiveIntegerField(default=1, verbose_name="Pezzi per Oggetto")
    order = models.PositiveIntegerField(default=1, verbose_name="Ordine")

    def __str__(self):
        if self.pieces_per_item > 1:
            return f"{self.project.name} - {self.name} (x{self.pieces_per_item})"
        return f"{self.project.name} - {self.name}"

    class Meta:
        verbose_name = "Parte Progetto"
        verbose_name_plural = "Parti Progetto"
        ordering = ['order']


# Modello per i File di Stampa Master (Template)
class MasterPrintFile(models.Model):
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="master_print_files")
    project_parts = models.ManyToManyField(ProjectPart, related_name="master_print_files", blank=True, verbose_name="Parti")
    name = models.CharField(max_length=200, verbose_name="Nome File")
    estimated_time_seconds = models.PositiveIntegerField(default=0)
    printer = models.ForeignKey(Printer, on_delete=models.SET_NULL, null=True, blank=True, verbose_name="Stampante")
    plate = models.ForeignKey(Plate, on_delete=models.SET_NULL, null=True, blank=True, verbose_name="Piatto")
    nozzle = models.CharField(max_length=10, default='0.4', blank=True, verbose_name="Nozzle (mm)")
    produced_quantity = models.PositiveIntegerField(default=1, verbose_name="Oggetti per Stampa")
    
    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        # Quando un file master viene salvato, aggiorniamo la data del progetto padre
        self.project.save()

    def delete(self, *args, **kwargs):
        project = self.project
        super().delete(*args, **kwargs)
        # Quando un file master viene eliminato, aggiorniamo la data del progetto padre
        project.save()

    @property
    def total_grams(self):
        if 'filament_usages' in getattr(self, '_prefetched_objects_cache', {}):
            return sum((u.grams_used for u in self.filament_usages.all()), Decimal('0.00'))
        return self.filament_usages.aggregate(total=Sum('grams_used'))['total'] or 0.0

    def __str__(self):
        return f"{self.project.name} - {self.name}"

# Modello per l'associazione Filamenti -> File Master
class MasterFilamentUsage(models.Model):
    master_print_file = models.ForeignKey(MasterPrintFile, on_delete=models.CASCADE, related_name='filament_usages')
    filament = models.ForeignKey(Filament, on_delete=models.CASCADE, verbose_name="Filamento Consigliato")
    grams_used = models.DecimalField(
        max_digits=7,
        decimal_places=2,
        default=0.00,
        verbose_name="Grammi Stimati"
    )

    def __str__(self):
        return f"{self.master_print_file.name} - {self.filament} ({self.grams_used}g)"

# Modello per i Progetti (ora Ordini di Lavoro)
class WorkOrder(models.Model):
    class Priority(models.TextChoices):
        URGENT = 'URGENT', 'Urgente'
        HIGH = 'HIGH', 'Alta'
        MEDIUM = 'MEDIUM', 'Media'
        LOW = 'LOW', 'Bassa'

    class Status(models.TextChoices):
        QUOTE = 'QUOTE', 'Preventivo'
        TODO = 'TODO', 'Da stampare'
        PRINTING = 'PRINTING', 'In stampa'
        PRINTED = 'PRINTED', 'Stampato'
        DONE = 'DONE', 'Completato'

    objects = WorkOrderManager()

    project = models.ForeignKey(Project, on_delete=models.SET_NULL, null=True, blank=True, related_name="work_orders", verbose_name="Progetto Master")
    custom_id = models.CharField(max_length=10, null=True, blank=True, unique=True, verbose_name="ID Personalizzato")
    name = models.CharField(max_length=200, verbose_name="Nome Progetto")
    created_at = models.DateTimeField(default=timezone.now, verbose_name="Creato il", db_index=True)
    priority = models.CharField(max_length=10, choices=Priority.choices, default=Priority.MEDIUM, verbose_name="Priorità")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.QUOTE, verbose_name="Status", db_index=True)
    completed_at = models.DateTimeField(null=True, blank=True, verbose_name="Data Completamento", db_index=True)
    category = models.ForeignKey(Category, on_delete=models.SET_NULL, null=True, blank=True, verbose_name="Categoria")
    quantity = models.PositiveIntegerField(default=1, verbose_name="Quantità oggetti ordine")
    delivery_date = models.DateField(null=True, blank=True, verbose_name="Data Consegna Prevista", db_index=True)
    notes = models.TextField(blank=True, verbose_name="Annotazioni")
    actual_quantity = models.PositiveIntegerField(default=0)
    produced_quantity = models.PositiveIntegerField(default=0)
    
    # Locking for multi-user sync
    locked_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='locked_projects')
    locked_at = models.DateTimeField(null=True, blank=True)

    def is_locked(self, user=None):
        if not self.locked_by or not self.locked_at:
            return False
        # Lock expires after 5 minutes
        if timezone.now() > self.locked_at + datetime.timedelta(minutes=5):
            return False
        if user and self.locked_by == user:
            return False
        return True

    @property
    def total_print_time(self):
        if hasattr(self, 'total_print_time_seconds'):
            total_seconds = self.total_print_time_seconds or 0
        elif 'print_files' in getattr(self, '_prefetched_objects_cache', {}):
            total_seconds = sum((pf.print_time_seconds or 0) for pf in self.print_files.all())
        else:
            total_seconds = self.print_files.aggregate(total=Sum('print_time_seconds'))['total'] or 0
        return str(datetime.timedelta(seconds=total_seconds))

    @property
    def remaining_print_time(self):
        if hasattr(self, 'remaining_print_time_seconds'):
            total_seconds = self.remaining_print_time_seconds or 0
        elif 'print_files' in getattr(self, '_prefetched_objects_cache', {}):
            total_seconds = sum(
                (pf.print_time_seconds or 0)
                for pf in self.print_files.all()
                if pf.status in ('PREPARE', 'TODO')
            )
        else:
            total_seconds = self.print_files.filter(status__in=['PREPARE', 'TODO']).aggregate(total=Sum('print_time_seconds'))['total'] or 0
        return str(datetime.timedelta(seconds=total_seconds))

    @property
    def progress(self):
        if hasattr(self, 'done_files_count') and hasattr(self, 'total_files_count'):
            return f"{self.done_files_count}/{self.total_files_count}"
        if 'print_files' in getattr(self, '_prefetched_objects_cache', {}):
            files = list(self.print_files.all())
            total_valid_files = sum(1 for pf in files if pf.status != 'FAILED')
            if total_valid_files == 0:
                return "0/0"
            done_files = sum(1 for pf in files if pf.status == 'DONE')
            return f"{done_files}/{total_valid_files}"
        total_valid_files = self.print_files.exclude(status='FAILED').count()
        if total_valid_files == 0:
            return "0/0"
        done_files = self.print_files.filter(status='DONE').count()
        return f"{done_files}/{total_valid_files}"

    @property
    def progress_percentage(self):
        if hasattr(self, 'progress_percentage_value'):
            return self.progress_percentage_value
        if 'print_files' in getattr(self, '_prefetched_objects_cache', {}):
            files = list(self.print_files.all())
            total_valid_files = sum(1 for pf in files if pf.status != 'FAILED')
            if total_valid_files == 0:
                return 0
            done_files = sum(1 for pf in files if pf.status == 'DONE')
            return (done_files * 100) / total_valid_files
        total_valid_files = self.print_files.exclude(status='FAILED').count()
        if total_valid_files == 0:
            return 0
        done_files = self.print_files.filter(status='DONE').count()
        return (done_files * 100) / total_valid_files

    @property
    def total_filament_grams(self):
        return FilamentUsage.objects.filter(print_file__work_order=self).aggregate(total=models.Sum('grams_used'))['total'] or 0

    @property
    def filament_summary(self):
        filament_names = Filament.objects.filter(
            spools__usages__print_file__work_order=self
        ).distinct().values_list('material', 'color_code', 'brand')
        return ", ".join([f"{mat}-{col}-{brand}" for mat, col, brand in filament_names])

    @property
    def total_material_cost(self):
        total_cost = Decimal('0.00')
        for print_file in self.print_files.all():
            for usage in print_file.filament_usages.all():
                if usage.spool and usage.spool.initial_weight_g > 0:
                    cost_per_gram = usage.spool.cost / Decimal(usage.spool.initial_weight_g)
                    total_cost += Decimal(usage.grams_used) * cost_per_gram
        return total_cost.quantize(Decimal('0.01'))

    # NUOVA PROPRIETA' per il costo totale comprensivo
    @property
    def full_total_cost(self):
        total_cost = Decimal('0.00')
        for print_file in self.print_files.all():
            # La property total_cost del PrintFile include già materiale, elettricità e usura
            total_cost += print_file.total_cost
        for worm in self.raw_materials.all():
            total_cost += worm.raw_material.average_unit_cost * Decimal(worm.quantity)
        return total_cost

    @property
    def suggested_price(self):
        if self.project and self.project.suggested_selling_price:
            return self.project.suggested_selling_price * Decimal(self.quantity)

        c_prod = self.full_total_cost
        if c_prod > 0:
            price = (c_prod * Decimal('1.5')) + (c_prod * Decimal('9.2')) / (c_prod + Decimal('1.0'))
            price_with_tax = (price / Decimal('0.95')) * Decimal('1.20')
            rounded_price = Decimal(math.ceil(price_with_tax * 2)) / Decimal('2.0')
            return rounded_price.quantize(Decimal('0.01'))
        return Decimal('0.00')

    @property
    def total_objects_printed(self):
        """Numero di oggetti finiti completi stampati, basato sul completamento di tutte le parti necessarie."""
        return self.completed_items

    @property
    def completed_items(self):
        """
        Calcola quanti oggetti finiti completi sono stati realizzati.
        Per ciascuna parte necessaria del Progetto Master:
        - pezzi stampati (DONE) per quella parte
        - divisi per i pezzi necessari per 1 oggetto (pieces_per_item)
        L'oggetto intero è pronto solo quando TUTTE le parti sono disponibili (collo di bottiglia).
        Se non ci sono parti definite, fa riferimento ai file DONE rispetto ai file totali.
        """
        wo_prefetched = getattr(self, '_prefetched_objects_cache', {})
        if 'print_files' in wo_prefetched:
            all_files = list(self.print_files.all())
            if not self.project_id:
                parts = []
            elif self.project and 'parts' in getattr(self.project, '_prefetched_objects_cache', {}):
                parts = list(self.project.parts.all())
            else:
                parts = None

            if parts is not None:
                if not parts:
                    valid_files = [pf for pf in all_files if pf.status != 'FAILED']
                    if not valid_files:
                        return 0
                    done_files = sum(1 for pf in valid_files if pf.status == 'DONE')
                    if done_files == len(valid_files):
                        return self.quantity
                    return int((done_files / len(valid_files)) * self.quantity)

                pieces_by_part = {}
                for pf in all_files:
                    if pf.status == 'DONE' and pf.project_part_id is not None:
                        pieces_by_part[pf.project_part_id] = pieces_by_part.get(pf.project_part_id, 0) + (pf.actual_quantity or 0)

                completed_per_part = []
                for part in parts:
                    pieces_needed = part.pieces_per_item or 1
                    pieces_printed = pieces_by_part.get(part.id, 0)
                    completed_per_part.append(pieces_printed // pieces_needed)

                if not completed_per_part:
                    return 0
                return min(self.quantity, min(completed_per_part))

        if not self.project or not self.project.parts.exists():
            # Senza parti: se tutti i file sono DONE, ha prodotto la quantità ordinata
            valid_files = self.print_files.exclude(status='FAILED')
            if not valid_files.exists():
                return 0
            done_files = valid_files.filter(status='DONE').count()
            if done_files == valid_files.count():
                return self.quantity
            return int((done_files / valid_files.count()) * self.quantity)

        # Con parti: calcoliamo i pezzi stampati per ogni parte
        parts = self.project.parts.all()
        completed_per_part = []
        for part in parts:
            pieces_needed = part.pieces_per_item or 1
            # Somma di actual_quantity dei file DONE associati a questa parte
            part_files = self.print_files.filter(project_part=part, status='DONE')
            pieces_printed = part_files.aggregate(total=Sum('actual_quantity'))['total'] or 0
            completed_per_part.append(pieces_printed // pieces_needed)

        if not completed_per_part:
            return 0
        return min(self.quantity, min(completed_per_part))

    @property
    def total_expected_pieces(self):
        """Oggetti finiti attesi dall'ordine (la quantità ordinata)."""
        return self.quantity

    @property
    def remaining_objects(self):
        """Oggetti finiti rimanenti da versare a magazzino."""
        return max(0, self.quantity - self.produced_quantity)

    @property
    def remaining_to_stock(self):
        return max(0, self.quantity - self.produced_quantity)

    @property
    def delivery_status_color(self):
        if not self.delivery_date:
            return "secondary"
        delta = (self.delivery_date - datetime.date.today()).days
        if delta < 0:
            return "danger border border-white"
        elif delta <= 1:
            return "danger"
        elif delta <= 3:
            return "warning text-dark"
        else:
            return "success"

    def get_remaining_for_output(self, output):
        """Calcola quanti pezzi di un determinato output devono ancora essere versati a magazzino."""
        if not self.project:
            return 0
        from django.db.models import Sum
        # In un ordine, 'quantity' è il numero di SET.
        num_sets = self.quantity
        total_expected = int(num_sets * output.quantity)
        
        from .models import StockItem
        produced = StockItem.objects.filter(work_order=self, name=output.name).aggregate(Sum('quantity'))['quantity__sum'] or 0
        return max(0, total_expected - produced)

    def get_printed_ready_to_stock_for_output(self, output):
        """
        Calcola quanti pezzi di un determinato output sono stati stampati (DONE) 
        ma non ancora versati a magazzino.
        """
        if not self.project:
            return 0
            
        from django.db.models import Sum
        # 1. Quanti pezzi totali sono stati stampati (DONE)
        total_printed = self.print_files.filter(status='DONE').aggregate(Sum('actual_quantity'))['actual_quantity__sum'] or 0
        
        # 2. Distribuzione proporzionale per questo output
        total_pieces_per_set = self.project.outputs.all().aggregate(Sum('quantity'))['quantity__sum'] or 1
        # Se l'output contribuisce per N pezzi su un totale di M nel set:
        proportion = Decimal(output.quantity) / Decimal(total_pieces_per_set)
        
        # Pezzi stampati teorici per questo output
        printed_for_output = int(Decimal(total_printed) * proportion)
        
        # 3. Sottraiamo quelli già versati a magazzino
        from .models import StockItem
        already_stocked = StockItem.objects.filter(work_order=self, name=output.name).aggregate(Sum('quantity'))['quantity__sum'] or 0
        
        return max(0, printed_for_output - already_stocked)

    def sync_status(self):
        """
        Sincronizza lo stato del progetto in base ai suoi print_files.
        - Se almeno uno è PRINTING -> Progetto = PRINTING.
        - Se tutti sono DONE/FAILED (e nessuno PRINTING/TODO) -> Progetto = PRINTED.
        - Se ce ne sono in TODO (e nessuno in PRINTING) -> Progetto = TODO.
        """
        if self.status in [self.Status.DONE, self.Status.QUOTE]:
            return

        # Recupera tutti i file del progetto
        files = self.print_files.all()
        if not files.exists():
            return

        if files.filter(status='PRINTING').exists():
            new_status = self.Status.PRINTING
        elif not files.filter(status__in=['PREPARE', 'TODO', 'PRINTING']).exists():
            # Se tutti i file sono DONE o FAILED
            new_status = self.Status.PRINTED
        else:
            # Ci sono dei TODO o PREPARE, ma niente in PRINTING
            new_status = self.Status.TODO
        
        if self.status != new_status:
            self.status = new_status
            self.save()

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        bump_global_version()

    def __str__(self):
        return self.name

    class Meta:
        verbose_name = "Ordine di Lavoro"
        verbose_name_plural = "Ordini di Lavoro"
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['status', 'completed_at'], name='wo_status_completed_idx'),
            models.Index(fields=['status', 'delivery_date'], name='wo_status_delivery_idx'),
        ]

# Modello per i singoli File di Stampa (.gcode)
class PrintFile(models.Model):
    class Status(models.TextChoices):
        PREPARE = 'PREPARE', 'Da Preparare'
        TODO = 'TODO', 'Da Stampare'
        PRINTING = 'PRINTING', 'In Stampa'
        DONE = 'DONE', 'Stampato'
        FAILED = 'FAILED', 'Fallito'

    name = models.CharField(max_length=200, verbose_name="Nome G-Code")
    work_order = models.ForeignKey(WorkOrder, on_delete=models.CASCADE, related_name="print_files", verbose_name="Ordine di Lavoro")
    master_print_file = models.ForeignKey(MasterPrintFile, on_delete=models.SET_NULL, null=True, blank=True, related_name="instances", verbose_name="Template Originale")
    project_part = models.ForeignKey(ProjectPart, on_delete=models.SET_NULL, null=True, blank=True, related_name="print_files", verbose_name="Parte")
    created_at = models.DateTimeField(default=timezone.now, verbose_name="Data Creazione")
    printer = models.ForeignKey(Printer, on_delete=models.SET_NULL, null=True, blank=True, verbose_name="Stampante Usata", related_name="print_files")
    plate = models.ForeignKey(Plate, on_delete=models.SET_NULL, null=True, blank=True, verbose_name="Piatto Usato")
    nozzle = models.CharField(max_length=10, default='0.4', blank=True, verbose_name="Nozzle (mm)")
    print_time_seconds = models.PositiveIntegerField(default=0, verbose_name="Tempo di Stampa (secondi)")
    spools = models.ManyToManyField('Spool', through='FilamentUsage', related_name="print_files_usage")
    status = models.CharField(max_length=15, choices=Status.choices, default=Status.TODO, verbose_name="Status Stampa", db_index=True)
    queue_position = models.PositiveIntegerField(default=0, verbose_name="Posizione in Coda")
    produced_quantity = models.PositiveIntegerField(default=1, verbose_name="Oggetti per Stampa")
    actual_quantity = models.PositiveIntegerField(default=0, verbose_name="Oggetti Stampati Effettivi")

    @property
    def print_time_formatted(self):
        return str(datetime.timedelta(seconds=self.print_time_seconds))

    @property
    def material_cost(self):
        total_cost = Decimal('0.00')
        for usage in self.filament_usages.all():
            if usage.spool and usage.spool.initial_weight_g > 0:
                cost_per_gram = usage.spool.cost / Decimal(usage.spool.initial_weight_g)
                total_cost += Decimal(usage.grams_used) * cost_per_gram
        return total_cost

    @property
    def electricity_cost(self):
        if not self.print_time_seconds or not self.printer or self.printer.power_consumption <= 0:
            return Decimal('0.00')

        cost_kwh = get_global_setting('electricity_cost_kwh', Decimal('0.25'))

        hours = Decimal(self.print_time_seconds) / Decimal(3600)
        kwh_used = (Decimal(self.printer.power_consumption) * hours) / Decimal(1000)
        return (kwh_used * cost_kwh)

    @property
    def wear_tear_cost(self):
        if not self.print_time_seconds:
            return Decimal('0.00')

        wear_cost_per_hour = get_global_setting('wear_tear_coefficient', Decimal('0.10'))

        hours = Decimal(self.print_time_seconds) / Decimal(3600)
        return (hours * wear_cost_per_hour)

    @property
    def total_cost(self):
        return self.material_cost + self.electricity_cost + self.wear_tear_cost

    @property
    def total_grams_used(self):
        if 'filament_usages' in getattr(self, '_prefetched_objects_cache', {}):
            return sum((u.grams_used for u in self.filament_usages.all()), Decimal('0.00'))
        return self.filament_usages.aggregate(total=Sum('grams_used'))['total'] or 0

    @property
    def filament_types_summary(self):
        filaments = Filament.objects.filter(spools__usages__print_file=self).distinct()
        if not filaments:
            return "N/D"
        return ", ".join([str(f) for f in filaments])

    def __str__(self):
        return self.name

    class Meta:
        verbose_name = "File di Stampa"
        verbose_name_plural = "File di Stampa"
        ordering = ['queue_position']
        indexes = [
            models.Index(fields=['work_order', 'status'], name='pf_wo_status_idx'),
            models.Index(fields=['printer', 'status', 'queue_position'], name='pf_printer_status_q_idx'),
            models.Index(fields=['status', 'created_at'], name='pf_status_created_idx'),
            models.Index(fields=['created_at'], name='pf_created_at_idx'),
        ]

# Modello per i Metodi di Pagamento
class PaymentMethod(models.Model):
    name = models.CharField(max_length=100, unique=True, verbose_name="Nome Metodo")
    balance = models.DecimalField(max_digits=10, decimal_places=2, default=0.00, verbose_name="Saldo Attuale")

    def __str__(self):
        return self.name

    class Meta:
        verbose_name = "Metodo di Pagamento"
        verbose_name_plural = "Metodi di Pagamento"

class StockItemQuerySet(models.QuerySet):
    def with_net_values(self):
        """
        Annotates net revenue and net profit at the DB level.
        Logic matches StockItem.get_net_revenue() (fee rounded half-up to 2 decimals via integer bps):
        - Satispay Business:
            - Storico (sold_at < 2026-09-04): 1% fee (100 bps)
            - Da 2026-09-04 (o privo di sold_at):
                - Pagamenti < 10€: 0% fee (0 bps)
                - Pagamenti >= 10€: 0.95% fee (95 bps)
        - SumUp / Sum Up: 1.95% fee (195 bps)
        - Others: 0 fee (0 bps)
        """
        from django.db.models import BigIntegerField, DecimalField, ExpressionWrapper, IntegerField, Q
        from django.db.models.functions import Cast, Floor, Round

        effective_date = datetime.date(2026, 9, 4)
        return self.annotate(
            # Coalesce to avoid null results in math
            safe_sale_price=Case(
                When(sale_price__isnull=True, then=Value(Decimal('0.00'))),
                default=F('sale_price'),
                output_field=DecimalField(max_digits=10, decimal_places=2),
            ),
            annotated_production_cost=ExpressionWrapper(
                F('material_cost') + F('labor_cost'),
                output_field=DecimalField(max_digits=10, decimal_places=2),
            ),
        ).annotate(
            annotated_total_gross=ExpressionWrapper(
                F('safe_sale_price') * F('quantity'),
                output_field=DecimalField(max_digits=12, decimal_places=2),
            ),
        ).annotate(
            annotated_gross_cents=Cast(
                Round(
                    ExpressionWrapper(
                        F('annotated_total_gross') * Value(100),
                        output_field=DecimalField(max_digits=14, decimal_places=2),
                    ),
                    0,
                    output_field=DecimalField(max_digits=14, decimal_places=0),
                ),
                output_field=BigIntegerField(),
            ),
            fee_bps=Case(
                When(payment_method__isnull=True, then=Value(0)),
                When(
                    Q(payment_method__name__icontains='satispay business') & Q(sold_at__lt=effective_date),
                    then=Value(100),
                ),
                When(
                    Q(payment_method__name__icontains='satispay business')
                    & (Q(sold_at__gte=effective_date) | Q(sold_at__isnull=True))
                    & Q(annotated_total_gross__lt=Decimal('10.00')),
                    then=Value(0),
                ),
                When(
                    Q(payment_method__name__icontains='satispay business')
                    & (Q(sold_at__gte=effective_date) | Q(sold_at__isnull=True))
                    & Q(annotated_total_gross__gte=Decimal('10.00')),
                    then=Value(95),
                ),
                When(payment_method__name__icontains='sumup', then=Value(195)),
                When(payment_method__name__icontains='sum up', then=Value(195)),
                default=Value(0),
                output_field=IntegerField(),
            ),
        ).annotate(
            annotated_fee_cents=Case(
                When(fee_bps=0, then=Value(0)),
                default=Cast(
                    Floor(
                        ExpressionWrapper(
                            (F('annotated_gross_cents') * F('fee_bps') + Value(5000)) / Value(10000),
                            output_field=DecimalField(max_digits=14, decimal_places=4),
                        )
                    ),
                    output_field=BigIntegerField(),
                ),
                output_field=BigIntegerField(),
            ),
        ).annotate(
            annotated_fee=Round(
                ExpressionWrapper(
                    F('annotated_fee_cents') * Value(Decimal('0.01')),
                    output_field=DecimalField(max_digits=12, decimal_places=4),
                ),
                2,
                output_field=DecimalField(max_digits=10, decimal_places=2),
            ),
        ).annotate(
            annotated_net_revenue=Round(
                ExpressionWrapper(
                    F('annotated_total_gross') - F('annotated_fee'),
                    output_field=DecimalField(max_digits=10, decimal_places=2),
                ),
                2,
                output_field=DecimalField(max_digits=10, decimal_places=2),
            ),
            annotated_net_profit=Round(
                ExpressionWrapper(
                    F('annotated_total_gross') - F('annotated_fee') - F('annotated_production_cost'),
                    output_field=DecimalField(max_digits=10, decimal_places=2),
                ),
                2,
                output_field=DecimalField(max_digits=10, decimal_places=2),
            ),
        )

# Modello per gli Oggetti a Magazzino
class SaleType(models.TextChoices):
    COMMERCIAL = 'COMMERCIAL', 'Commerciale'
    PERSONAL = 'PERSONAL', 'Personale'

class StockItem(models.Model):
    class Status(models.TextChoices):
        POST_PROD = 'POST_PROD', 'Post-Produzione'
        IN_STOCK = 'IN_STOCK', 'A Magazzino'
        CONSIGNMENT = 'CONSIGNMENT', 'Conto Vendita'
        SOLD = 'SOLD', 'Venduto'

    work_order = models.ForeignKey(WorkOrder, on_delete=models.SET_NULL, null=True, blank=True, verbose_name="Ordine di Lavoro Originale")
    custom_id = models.CharField(max_length=10, null=True, blank=True, verbose_name="ID Personalizzato")
    name = models.CharField(max_length=200, verbose_name="Nome Oggetto")
    quantity = models.PositiveIntegerField(default=1, verbose_name="Quantità")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.POST_PROD, verbose_name="Stato", db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Aggiunto il", db_index=True)
    material_cost = models.DecimalField(max_digits=10, decimal_places=2, default=0.00, verbose_name="Costo Materiali")
    labor_cost = models.DecimalField(max_digits=10, decimal_places=2, default=0.00, verbose_name="Costo Manodopera")
    suggested_price = models.DecimalField(max_digits=10, decimal_places=2, default=0.00, verbose_name="Prezzo di Vendita Previsto")
    sold_at = models.DateField(null=True, blank=True, verbose_name="Data Vendita", db_index=True)
    sale_price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, verbose_name="Prezzo di Vendita")
    payment_method = models.ForeignKey(PaymentMethod, on_delete=models.SET_NULL, null=True, blank=True, verbose_name="Metodo di Pagamento")
    sold_to = models.CharField(max_length=100, blank=True, verbose_name="Venduto a (o rimborsato da)")
    notes = models.TextField(blank=True, verbose_name="Note sulla vendita")

    # Locking for multi-user sync
    locked_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='locked_stock')
    locked_at = models.DateTimeField(null=True, blank=True)

    def is_locked(self, user=None):
        if not self.locked_by or not self.locked_at:
            return False
        if timezone.now() > self.locked_at + datetime.timedelta(minutes=5):
            return False
        if user and self.locked_by == user:
            return False
        return True

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        bump_global_version()

    objects = StockItemQuerySet.as_manager()

    @property
    def total_cost(self):
        """Material cost + Labor cost."""
        return (self.material_cost or Decimal('0.00')) + (self.labor_cost or Decimal('0.00'))

    def get_net_revenue(self):
        """
        Calculates the revenue after commissions based on payment method.
        Treats current sale_price as GROSS.
        Returns total revenue (price * qty) minus fees.
        """
        total_gross = (self.sale_price or Decimal('0.00')) * self.quantity
        if not self.payment_method:
            return total_gross

        method_name = self.payment_method.name.lower()
        if 'satispay business' in method_name:
            effective_date = datetime.date(2026, 9, 4)
            if self.sold_at and self.sold_at < effective_date:
                fee_rate = Decimal('0.01')  # 1% fee storica
            elif total_gross < Decimal('10.00'):
                return total_gross  # 0% fee sotto i 10€
            else:
                fee_rate = Decimal('0.0095')  # 0.95% fee da 10€ in su
        elif 'sumup' in method_name or 'sum up' in method_name:
            fee_rate = Decimal('0.0195')  # 1.95% fee
        else:
            return total_gross

        fee = (total_gross * fee_rate).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        return total_gross - fee

    def get_net_profit(self):
        """Net revenue minus total production cost."""
        return self.get_net_revenue() - self.total_cost

    @property
    def cost_per_item(self):
        if self.quantity > 0:
            return (self.material_cost / self.quantity).quantize(Decimal('0.01'))
        return Decimal('0.00')

    def __str__(self):
        return f"{self.name} (x{self.quantity}) - {self.get_status_display()}"

    class Meta:
        verbose_name = "Oggetto a Magazzino"
        verbose_name_plural = "Oggetti a Magazzino"
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['status', 'sold_at'], name='si_status_sold_at_idx'),
            models.Index(fields=['status', 'created_at'], name='si_status_created_idx'),
        ]


def get_next_custom_id(year=None):
    """
    Generates the next progressive custom_id for the given year (or current year).
    Format: YYNNN (e.g., 26001, 26002, ...)
    Accounts for both WorkOrder and StockItem custom_ids to prevent collisions.
    """
    if year is None:
        year = timezone.now().year
    elif isinstance(year, str):
        year = int(year) if year.isdigit() else timezone.now().year
    
    year_prefix = f"{year % 100:02d}"
    max_seq = 0
    
    # Check WorkOrder custom_ids
    for cid in WorkOrder.objects.filter(custom_id__startswith=year_prefix).values_list('custom_id', flat=True):
        if cid and cid.startswith(year_prefix):
            suffix = cid[len(year_prefix):]
            if suffix.isdigit():
                max_seq = max(max_seq, int(suffix))
                
    # Check StockItem custom_ids
    for cid in StockItem.objects.filter(custom_id__startswith=year_prefix).values_list('custom_id', flat=True):
        if cid and cid.startswith(year_prefix):
            suffix = cid[len(year_prefix):]
            if suffix.isdigit():
                max_seq = max(max_seq, int(suffix))
                
    new_seq = max_seq + 1
    return f"{year_prefix}{new_seq:03d}"


class ExpenseCategory(models.Model):
    name = models.CharField(max_length=100, unique=True, verbose_name="Nome Categoria Spesa")

    def __str__(self):
        return self.name

    class Meta:
        verbose_name = "Categoria Spesa"
        verbose_name_plural = "Categorie Spesa"

class Expense(models.Model):
    description = models.CharField(max_length=255, verbose_name="Descrizione")
    amount = models.DecimalField(max_digits=10, decimal_places=2, verbose_name="Importo (€)")
    category = models.ForeignKey(ExpenseCategory, on_delete=models.SET_NULL, null=True, blank=True, verbose_name="Categoria")
    expense_date = models.DateField(default=timezone.now, verbose_name="Data Spesa")
    payment_method = models.ForeignKey('PaymentMethod', on_delete=models.SET_NULL, null=True, blank=True, verbose_name="Pagato con")
    notes = models.TextField(blank=True, verbose_name="Note")

    def __str__(self):
        return f"{self.description} - {self.amount}€"

    class Meta:
        verbose_name = "Spesa"
        verbose_name_plural = "Spese"
        ordering = ['-expense_date']
        indexes = [
            models.Index(fields=['expense_date'], name='exp_date_idx'),
        ]

class Transfer(models.Model):
    source = models.ForeignKey(
        PaymentMethod,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='outgoing_transfers',
        verbose_name="Da Conto"
    )
    destination = models.ForeignKey(
        PaymentMethod,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='incoming_transfers',
        verbose_name="A Conto"
    )
    amount = models.DecimalField(max_digits=10, decimal_places=2, verbose_name="Importo (€)")
    transfer_date = models.DateField(default=timezone.localdate, verbose_name="Data Trasferimento")
    notes = models.TextField(blank=True, verbose_name="Note")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Creato il")

    def __str__(self):
        return f"{self.source or '?'} → {self.destination or '?'} - {self.amount}€ ({self.transfer_date})"

    class Meta:
        verbose_name = "Trasferimento"
        verbose_name_plural = "Trasferimenti"
        ordering = ['-transfer_date', '-id']
        indexes = [
            models.Index(fields=['transfer_date'], name='transfer_date_idx'),
        ]

class MaintenanceLog(models.Model):
    printer = models.ForeignKey(Printer, on_delete=models.CASCADE, related_name='maintenance_logs', verbose_name="Stampante")
    log_date = models.DateField(default=timezone.now, verbose_name="Data Intervento")
    description = models.CharField(max_length=255, verbose_name="Descrizione Intervento")
    notes = models.TextField(blank=True, verbose_name="Note Aggiuntive")
    cost = models.DecimalField(max_digits=10, decimal_places=2, default=0.00, verbose_name="Costo Ricambi (€)")

    def __str__(self):
        return f"Manutenzione su {self.printer.name} il {self.log_date}"

    class Meta:
        verbose_name = "Log Manutenzione"
        verbose_name_plural = "Log Manutenzioni"
        ordering = ['-log_date']

class GlobalSetting(models.Model):
    key = models.CharField(max_length=100, unique=True, verbose_name="Chiave Impostazione")
    value = models.DecimalField(max_digits=10, decimal_places=4, verbose_name="Valore")

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        cache.delete(f'{GLOBAL_SETTING_CACHE_PREFIX}{self.key}')
        if self.key == 'app_last_updated':
            cache.delete(APP_VERSION_CACHE_KEY)

    def delete(self, *args, **kwargs):
        key = self.key
        res = super().delete(*args, **kwargs)
        cache.delete(f'{GLOBAL_SETTING_CACHE_PREFIX}{key}')
        if key == 'app_last_updated':
            cache.delete(APP_VERSION_CACHE_KEY)
        return res

    def __str__(self):
        return self.key

class Quote(models.Model):
    name = models.CharField(max_length=255, verbose_name="Nome Preventivo")
    total_cost = models.DecimalField(max_digits=10, decimal_places=2, verbose_name="Costo Totale")
    details = models.JSONField(verbose_name="Dettagli Preventivo")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Creato il")

    def __str__(self):
        return f"{self.name} - {self.total_cost}€"

    class Meta:
        ordering = ['-created_at']

class Notification(models.Model):
    class NotificationLevel(models.TextChoices):
        INFO = 'INFO', 'Info'
        SUCCESS = 'SUCCESS', 'Successo'
        WARNING = 'WARNING', 'Attenzione'
        DANGER = 'DANGER', 'Pericolo'

    class NotificationCategory(models.TextChoices):
        NOTE = 'NOTE', 'Promemoria'
        ORDER = 'ORDER', 'Ordini'
        SPOOL = 'SPOOL', 'Bobine'
        RAW_MATERIAL = 'RAW_MATERIAL', 'Materie Prime'
        SYSTEM = 'SYSTEM', 'Sistema'

    message = models.CharField(max_length=255, verbose_name="Messaggio")
    level = models.CharField(max_length=10, choices=NotificationLevel.choices, default=NotificationLevel.INFO)
    category = models.CharField(
        max_length=20,
        choices=NotificationCategory.choices,
        default=NotificationCategory.SYSTEM,
        db_index=True,
        verbose_name="Categoria"
    )
    alert_key = models.CharField(
        max_length=100,
        unique=True,
        null=True,
        blank=True,
        db_index=True,
        verbose_name="Chiave Alert"
    )
    is_read = models.BooleanField(default=False, verbose_name="Letta", db_index=True)
    is_dismissed = models.BooleanField(default=False, verbose_name="Ignorata", db_index=True)
    is_resolved = models.BooleanField(default=False, verbose_name="Risolta", db_index=True)
    resolved_at = models.DateTimeField(null=True, blank=True, verbose_name="Risolta il")
    meta = models.JSONField(default=dict, blank=True, verbose_name="Metadati")
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    related_url = models.CharField(max_length=255, blank=True, null=True)

    def __str__(self):
        return self.message

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['is_read', 'created_at'], name='notif_read_created_idx'),
            models.Index(
                fields=['is_dismissed', 'is_resolved', 'is_read', 'created_at'],
                name='notif_active_state_idx'
            ),
        ]


# Modelli per la gestione delle Materie Prime (Magazzino e associazione con oggetti/ordini)

class RawMaterial(models.Model):
    name = models.CharField(max_length=200, unique=True, verbose_name="Nome Materia Prima")
    notes = models.TextField(blank=True, verbose_name="Note")

    objects = RawMaterialManager()

    def __str__(self):
        return self.name

    @property
    def total_purchased(self):
        if hasattr(self, 'annotated_total_purchased'):
            return self.annotated_total_purchased
        return self.purchases.aggregate(total=Sum('quantity'))['total'] or 0

    @property
    def total_used(self):
        if hasattr(self, 'annotated_total_used'):
            return self.annotated_total_used
        return self.work_order_usages.filter(work_order__status='DONE').aggregate(total=Sum('quantity'))['total'] or 0

    @property
    def total_pending(self):
        if hasattr(self, 'annotated_total_pending'):
            return self.annotated_total_pending
        return self.work_order_usages.filter(work_order__status__in=['TODO', 'PRINTING', 'PRINTED']).aggregate(total=Sum('quantity'))['total'] or 0

    @property
    def remaining_quantity(self):
        """Quantità rimanente in magazzino (comprata - consumata in ordini completati)."""
        if hasattr(self, 'annotated_remaining_quantity'):
            return self.annotated_remaining_quantity
        return max(0, self.total_purchased - self.total_used)

    @property
    def available_quantity(self):
        """Quantità disponibile (rimanente - impegnata in ordini attivi)."""
        if hasattr(self, 'annotated_available_quantity'):
            return self.annotated_available_quantity
        return self.remaining_quantity - self.total_pending

    @property
    def average_unit_cost(self):
        if hasattr(self, 'annotated_total_cost') and hasattr(self, 'annotated_total_purchased'):
            total_qty = self.annotated_total_purchased or 0
            if total_qty == 0:
                return Decimal('0.00')
            total_cost = Decimal(str(self.annotated_total_cost or '0.00'))
            return (total_cost / Decimal(total_qty)).quantize(Decimal('0.01'))
        if hasattr(self, 'annotated_average_unit_cost'):
            val = self.annotated_average_unit_cost
            if val is None:
                return Decimal('0.00')
            return Decimal(str(val)).quantize(Decimal('0.01'))
        total_qty = self.purchases.aggregate(total=Sum('quantity'))['total'] or 0
        if total_qty == 0:
            return Decimal('0.00')
        total_cost = self.purchases.aggregate(total=Sum('cost'))['total'] or Decimal('0.00')
        return (total_cost / Decimal(total_qty)).quantize(Decimal('0.01'))

    class Meta:
        verbose_name = "Materia Prima"
        verbose_name_plural = "Materie Prime"
        ordering = ['name']


class RawMaterialPurchase(models.Model):
    raw_material = models.ForeignKey(RawMaterial, on_delete=models.CASCADE, related_name='purchases', verbose_name="Materia Prima")
    quantity = models.PositiveIntegerField(verbose_name="Quantità Acquistata")
    cost = models.DecimalField(max_digits=10, decimal_places=2, verbose_name="Costo Totale (€)")
    purchase_date = models.DateField(default=timezone.now, verbose_name="Data Acquisto", db_index=True)
    purchase_link = models.URLField(max_length=512, blank=True, null=True, verbose_name="Link Acquisto")
    payment_method = models.ForeignKey(PaymentMethod, on_delete=models.SET_NULL, null=True, blank=True, verbose_name="Pagato con")
    expense = models.OneToOneField(Expense, on_delete=models.SET_NULL, null=True, blank=True, related_name='raw_material_purchase')

    def __str__(self):
        return f"Acquisto {self.quantity}x {self.raw_material.name} del {self.purchase_date.strftime('%d/%m/%y')}"

    class Meta:
        verbose_name = "Acquisto Materia Prima"
        verbose_name_plural = "Acquisti Materie Prime"
        ordering = ['-purchase_date']


class ProjectRawMaterial(models.Model):
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='raw_materials', verbose_name="Progetto Master")
    raw_material = models.ForeignKey(RawMaterial, on_delete=models.CASCADE, related_name='project_usages', verbose_name="Materia Prima")
    quantity = models.PositiveIntegerField(default=1, verbose_name="Quantità Utilizzata")

    def __str__(self):
        return f"{self.quantity}x {self.raw_material.name} per {self.project.name}"

    class Meta:
        verbose_name = "Materia Prima Progetto"
        verbose_name_plural = "Materie Prime Progetto"
        unique_together = ('project', 'raw_material')


class WorkOrderRawMaterial(models.Model):
    work_order = models.ForeignKey(WorkOrder, on_delete=models.CASCADE, related_name='raw_materials', verbose_name="Ordine di Lavoro")
    raw_material = models.ForeignKey(RawMaterial, on_delete=models.CASCADE, related_name='work_order_usages', verbose_name="Materia Prima")
    quantity = models.PositiveIntegerField(default=1, verbose_name="Quantità Utilizzata")

    def __str__(self):
        return f"{self.quantity}x {self.raw_material.name} per {self.work_order.name}"

    @property
    def is_insufficient(self):
        return self.raw_material.available_quantity < 0

    @property
    def shortage_quantity(self):
        avail = self.raw_material.available_quantity
        if avail < 0:
            return abs(avail)
        return 0

    class Meta:
        verbose_name = "Materia Prima Ordine"
        verbose_name_plural = "Materie Prime Ordine"
        unique_together = ('work_order', 'raw_material')


class Note(models.Model):
    class Category(models.TextChoices):
        PURCHASE = 'PURCHASE', 'Acquisti / Forniture'
        MAINTENANCE = 'MAINTENANCE', 'Manutenzione'
        PRODUCTION = 'PRODUCTION', 'Produzione'
        GENERAL = 'GENERAL', 'Generale'

    class Priority(models.TextChoices):
        LOW = 'LOW', 'Bassa'
        MEDIUM = 'MEDIUM', 'Media'
        HIGH = 'HIGH', 'Alta'
        URGENT = 'URGENT', 'Urgente'

    title = models.CharField(max_length=200, verbose_name="Titolo / Promemoria")
    description = models.TextField(blank=True, verbose_name="Descrizione / Dettagli")
    category = models.CharField(max_length=20, choices=Category.choices, default=Category.PURCHASE, verbose_name="Categoria", db_index=True)
    priority = models.CharField(max_length=10, choices=Priority.choices, default=Priority.MEDIUM, verbose_name="Priorità")
    due_date = models.DateField(null=True, blank=True, verbose_name="Data Scadenza / Promemoria", db_index=True)
    is_completed = models.BooleanField(default=False, verbose_name="Completato", db_index=True)
    completed_at = models.DateTimeField(null=True, blank=True, verbose_name="Completato il")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Creato il", db_index=True)

    filament = models.ForeignKey(Filament, on_delete=models.SET_NULL, null=True, blank=True, related_name="reminder_notes", verbose_name="Filamento")
    raw_material = models.ForeignKey(RawMaterial, on_delete=models.SET_NULL, null=True, blank=True, related_name="reminder_notes", verbose_name="Materia Prima")
    printer = models.ForeignKey(Printer, on_delete=models.SET_NULL, null=True, blank=True, related_name="reminder_notes", verbose_name="Stampante")
    work_order = models.ForeignKey(WorkOrder, on_delete=models.SET_NULL, null=True, blank=True, related_name="reminder_notes", verbose_name="Ordine di Lavoro")

    def __str__(self):
        return self.title

    @property
    def is_overdue(self):
        if self.due_date and not self.is_completed:
            return self.due_date < timezone.now().date()
        return False

    @property
    def is_due_today(self):
        if self.due_date and not self.is_completed:
            return self.due_date == timezone.now().date()
        return False

    class Meta:
        verbose_name = "Nota / Promemoria"
        verbose_name_plural = "Note e Promemoria"
        ordering = ['is_completed', '-created_at']

