from django.db import models
from django.db.models import Sum, Case, When, Value, DecimalField, F, IntegerField, ExpressionWrapper, FloatField, Count, Exists
from django.db.models.functions import Coalesce, Cast
from decimal import Decimal


class WorkOrderQuerySet(models.QuerySet):
    def with_annotations(self, include_material_cost=True):
        """
        Applies standard annotations used in dashboards:
        - total_print_time_seconds
        - remaining_print_time_seconds
        - is_printing_any
        - total_files_count / done_files_count / progress_percentage_value
        - annotated_material_cost (optional)
        Uses Subqueries to avoid duplication from joins.
        """
        from django.db.models import OuterRef, Subquery
        from .models import PrintFile, FilamentUsage

        # 1. Total Print Time Subquery
        total_time_sub = PrintFile.objects.filter(
            work_order=OuterRef('pk')
        ).values('work_order').annotate(
            total=Sum('print_time_seconds')
        ).values('total')

        # 2. Remaining Print Time Subquery (includes PREPARE and TODO to match model property)
        remaining_time_sub = PrintFile.objects.filter(
            work_order=OuterRef('pk'),
            status__in=['PREPARE', 'TODO']
        ).values('work_order').annotate(
            total=Sum('print_time_seconds')
        ).values('total')

        # 3. Printing status check (any file printing?)
        is_printing_sub = Exists(
            PrintFile.objects.filter(work_order=OuterRef('pk'), status='PRINTING')
        )

        # 4. Progress percentage subqueries (done files / valid files)
        total_files_sub = PrintFile.objects.filter(
            work_order=OuterRef('pk')
        ).exclude(status='FAILED').values('work_order').annotate(
            count=Count('id')
        ).values('count')

        done_files_sub = PrintFile.objects.filter(
            work_order=OuterRef('pk'),
            status='DONE'
        ).values('work_order').annotate(
            count=Count('id')
        ).values('count')

        annotations = {
            'priority_order': Case(
                When(priority='URGENT', then=Value(0)),
                When(priority='HIGH', then=Value(1)),
                When(priority='MEDIUM', then=Value(2)),
                When(priority='LOW', then=Value(3)),
                default=Value(4),
                output_field=IntegerField()
            ),
            'total_print_time_seconds': Coalesce(Subquery(total_time_sub), Value(0), output_field=IntegerField()),
            'remaining_print_time_seconds': Coalesce(Subquery(remaining_time_sub), Value(0), output_field=IntegerField()),
            'is_printing_any': Case(
                When(is_printing_sub, then=Value(1)),
                default=Value(0),
                output_field=IntegerField()
            ),
            'total_files_count': Coalesce(Subquery(total_files_sub), Value(0), output_field=IntegerField()),
            'done_files_count': Coalesce(Subquery(done_files_sub), Value(0), output_field=IntegerField()),
        }

        if include_material_cost:
            cost_sub = FilamentUsage.objects.filter(
                print_file__work_order=OuterRef('pk')
            ).annotate(
                usage_cost=Case(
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
            ).values('print_file__work_order').annotate(
                total=Sum('usage_cost')
            ).values('total')

            annotations['annotated_material_cost'] = Coalesce(
                Subquery(cost_sub),
                Decimal('0.00'),
                output_field=DecimalField(max_digits=16, decimal_places=2)
            )

        return self.annotate(**annotations).annotate(
            progress_percentage_value=Case(
                When(total_files_count=0, then=Value(0.0)),
                default=ExpressionWrapper(
                    F('done_files_count') * 100.0 / F('total_files_count'),
                    output_field=FloatField()
                ),
                output_field=FloatField()
            )
        )


class WorkOrderManager(models.Manager):
    def get_queryset(self):
        return WorkOrderQuerySet(self.model, using=self._db)

    def with_annotations(self, include_material_cost=True):
        return self.get_queryset().with_annotations(include_material_cost=include_material_cost)


class SpoolQuerySet(models.QuerySet):
    def with_weights(self):
        """Annotates used, pending, and remaining weights in a single SQL query."""
        from django.db.models import OuterRef, Subquery
        from .models import FilamentUsage

        used_sub = FilamentUsage.objects.filter(
            spool=OuterRef('pk'),
            print_file__status__in=['DONE', 'FAILED']
        ).values('spool').annotate(s=Sum('grams_used')).values('s')

        pending_sub = FilamentUsage.objects.filter(
            spool=OuterRef('pk'),
            print_file__status__in=['TODO', 'PRINTING'],
            print_file__work_order__status__in=['TODO', 'PRINTING'],
        ).values('spool').annotate(s=Sum('grams_used')).values('s')

        return self.annotate(
            annotated_used_weight=Coalesce(
                Subquery(used_sub, output_field=DecimalField(max_digits=10, decimal_places=2)),
                Decimal('0.00'),
                output_field=DecimalField(max_digits=10, decimal_places=2),
            ),
            annotated_pending_weight=Coalesce(
                Subquery(pending_sub, output_field=DecimalField(max_digits=10, decimal_places=2)),
                Decimal('0.00'),
                output_field=DecimalField(max_digits=10, decimal_places=2),
            ),
        ).annotate(
            annotated_remaining_weight=ExpressionWrapper(
                Cast('initial_weight_g', DecimalField(max_digits=10, decimal_places=2))
                + F('weight_adjustment')
                - F('annotated_used_weight'),
                output_field=DecimalField(max_digits=10, decimal_places=2),
            )
        )


class SpoolManager(models.Manager):
    def get_queryset(self):
        return SpoolQuerySet(self.model, using=self._db)

    def with_weights(self):
        return self.get_queryset().with_weights()


class RawMaterialQuerySet(models.QuerySet):
    def with_stock_info(self):
        from django.db.models import OuterRef, Subquery
        from .models import RawMaterialPurchase, WorkOrderRawMaterial

        purchased_sub = RawMaterialPurchase.objects.filter(
            raw_material=OuterRef('pk')
        ).values('raw_material').annotate(
            total=Sum('quantity')
        ).values('total')

        cost_sub = RawMaterialPurchase.objects.filter(
            raw_material=OuterRef('pk')
        ).values('raw_material').annotate(
            total=Sum('cost')
        ).values('total')

        used_sub = WorkOrderRawMaterial.objects.filter(
            raw_material=OuterRef('pk'),
            work_order__status='DONE'
        ).values('raw_material').annotate(
            total=Sum('quantity')
        ).values('total')

        pending_sub = WorkOrderRawMaterial.objects.filter(
            raw_material=OuterRef('pk'),
            work_order__status__in=['TODO', 'PRINTING', 'PRINTED']
        ).values('raw_material').annotate(
            total=Sum('quantity')
        ).values('total')

        return self.annotate(
            annotated_total_purchased=Coalesce(Subquery(purchased_sub), Value(0), output_field=IntegerField()),
            annotated_total_cost=Coalesce(Subquery(cost_sub), Decimal('0.00'), output_field=DecimalField()),
            annotated_total_used=Coalesce(Subquery(used_sub), Value(0), output_field=IntegerField()),
            annotated_total_pending=Coalesce(Subquery(pending_sub), Value(0), output_field=IntegerField()),
        ).annotate(
            annotated_remaining_quantity=Case(
                When(annotated_total_purchased__gt=F('annotated_total_used'),
                     then=F('annotated_total_purchased') - F('annotated_total_used')),
                default=Value(0),
                output_field=IntegerField()
            )
        ).annotate(
            annotated_available_quantity=F('annotated_remaining_quantity') - F('annotated_total_pending'),
            annotated_average_unit_cost=Case(
                When(annotated_total_purchased=0, then=Value(0.0)),
                default=ExpressionWrapper(
                    Cast('annotated_total_cost', FloatField()) / Cast('annotated_total_purchased', FloatField()),
                    output_field=FloatField(),
                ),
                output_field=FloatField(),
            )
        )


class RawMaterialManager(models.Manager):
    def get_queryset(self):
        return RawMaterialQuerySet(self.model, using=self._db)

    def with_stock_info(self):
        return self.get_queryset().with_stock_info()
