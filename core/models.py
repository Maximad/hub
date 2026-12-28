import hashlib
import re
import secrets
import uuid
from pathlib import Path

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone
from decimal import Decimal


def _arabic_first(obj, *fields, fallback='—'):
    for field in fields:
        value = getattr(obj, field, '')
        if value:
            return str(value)
    # Django requires ``__str__`` to return an actual string. Old imported rows
    # can have NULL in every display column, including the nominal fallback.
    return str(fallback) if fallback else '—'




validate_hex_color = RegexValidator(
    regex=r'^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$',
    message='أدخل لوناً بصيغة HEX مثل #0f5f57 أو #fff.',
)

def validate_font_upload(file_obj):
    ext = Path(file_obj.name).suffix.lower()
    if ext not in {'.woff', '.woff2', '.ttf', '.otf'}:
        raise ValidationError('صيغة الخط غير مسموحة. الصيغ المسموحة: woff, woff2, ttf, otf.')
    if file_obj.size and file_obj.size > 2 * 1024 * 1024:
        raise ValidationError('حجم ملف الخط يجب ألا يتجاوز 2MB.')


class TimeStampedModel(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class PublicCodeModel(models.Model):
    public_code = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)

    class Meta:
        abstract = True


class Room(TimeStampedModel, PublicCodeModel):
    name_ar = models.CharField(max_length=120)
    name_en = models.CharField(max_length=120, blank=True)

    def __str__(self):
        return _arabic_first(self, 'name_ar', 'name_en', fallback=str(self.public_code)[:8])


class TableArea(TimeStampedModel, PublicCodeModel):
    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name='tables')
    name_ar = models.CharField(max_length=120)
    name_en = models.CharField(max_length=120, blank=True)
    qr_token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)

    @property
    def display_name(self):
        return _arabic_first(self, 'name_ar', 'name_en', fallback=str(self.qr_token)[:8])

    @property
    def room_display_name(self):
        if not self.room_id:
            return ''
        return _arabic_first(self.room, 'name_ar', 'name_en', fallback=str(self.room.public_code)[:8])

    def __str__(self):
        table_name = self.display_name
        room_name = self.room_display_name
        return f'{table_name} — {room_name}' if room_name else table_name


class Category(TimeStampedModel, PublicCodeModel):
    name_ar = models.CharField(max_length=120)
    name_en = models.CharField(max_length=120, blank=True)
    description_ar = models.TextField(blank=True)
    description_en = models.TextField(blank=True)

    def __str__(self):
        return _arabic_first(self, 'name_ar', 'name_en', fallback=str(self.public_code)[:8])


class Product(TimeStampedModel, PublicCodeModel):
    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name='products')
    name_ar = models.CharField(max_length=120)
    name_en = models.CharField(max_length=120, blank=True)
    description_ar = models.TextField(blank=True)
    description_en = models.TextField(blank=True)
    price_syp = models.PositiveIntegerField()
    is_available = models.BooleanField(default=True)
    sort_order = models.IntegerField(default=0)

    menu_sections = models.ManyToManyField('catalog.MenuSection', blank=True, related_name='products')
    tags = models.ManyToManyField('catalog.Tag', blank=True, related_name='products')

    class ItemType(models.TextChoices):
        BEVERAGE = 'beverage', 'Beverage'
        FOOD = 'food', 'Food'
        SERVICE = 'service', 'Service'
        EVENT_TICKET = 'event_ticket', 'Event Ticket'
        RESERVATION = 'reservation', 'Reservation'
        MEMBERSHIP = 'membership', 'Membership'
        RETAIL = 'retail', 'Retail'
        ADDON = 'addon', 'Addon'

    class BeverageType(models.TextChoices):
        COFFEE='coffee','Coffee'; TEA='tea','Tea'; MATE='mate','Mate'; JUICE='juice','Juice'; ZHOURAT='zhourat','Zhourat'; LOCAL='local','Local'; ARAK='arak','Arak'; WINE='wine','Wine'; BEER='beer','Beer'; COCKTAIL='cocktail','Cocktail'; OTHER='other','Other'

    class FoodType(models.TextChoices):
        HUB_FOOD='hub_food','Hub Food'; VENDOR_FOOD='vendor_food','Vendor Food'; GUEST_CHEF='guest_chef','Guest Chef'; SNACK='snack','Snack'; DAILY_DISH='daily_dish','Daily Dish'; OTHER='other','Other'

    class ServiceType(models.TextChoices):
        INTERNET='internet','Internet'; WORKSPACE='workspace','Workspace'; TABLE_RESERVATION='table_reservation','Table Reservation'; ROOM_BOOKING='room_booking','Room Booking'; WORKSHOP='workshop','Workshop'; OTHER='other','Other'

    class ProductType(models.TextChoices):
        FOOD = 'food', 'طعام'
        DRINK = 'drink', 'مشروب'
        SERVICE = 'service', 'خدمة'
        INTERNET = 'internet', 'إنترنت'
        EVENT = 'event', 'فعالية'
        MEMBERSHIP = 'membership', 'عضوية'
        OTHER = 'other', 'أخرى'

    product_type = models.CharField('نوع التشغيل', max_length=20, choices=ProductType.choices, default=ProductType.OTHER)
    item_type = models.CharField(max_length=30, choices=ItemType.choices, default=ItemType.BEVERAGE)
    beverage_type = models.CharField(max_length=30, choices=BeverageType.choices, blank=True)
    food_type = models.CharField(max_length=30, choices=FoodType.choices, blank=True)
    service_type = models.CharField(max_length=30, choices=ServiceType.choices, blank=True)
    prep_station_ref = models.ForeignKey('catalog.PrepStation', on_delete=models.SET_NULL, null=True, blank=True, verbose_name='محطة التحضير')
    requires_preparation = models.BooleanField('يحتاج تحضير', default=False)
    visible_on_pos = models.BooleanField('ظاهر في نقطة البيع', default=True)
    orderable_on_pos = models.BooleanField('قابل للطلب من نقطة البيع', default=True)
    vendor = models.ForeignKey('vendors.Vendor', on_delete=models.SET_NULL, null=True, blank=True)
    is_alcoholic = models.BooleanField(default=False)
    age_restricted = models.BooleanField(default=False)
    visible_on_qr = models.BooleanField(default=True)
    orderable_on_qr = models.BooleanField(default=True)
    requires_staff_confirmation = models.BooleanField(default=False)
    available_for_events = models.BooleanField(default=True)
    available_for_takeaway = models.BooleanField(default=False)
    not_discountable = models.BooleanField(default=False)
    cost_syp = models.PositiveIntegerField(null=True, blank=True)
    estimated_unit_cost_syp = models.PositiveIntegerField('الكلفة التقديرية', null=True, blank=True)
    cost_notes = models.TextField('ملاحظات الكلفة', blank=True)
    cost_updated_at = models.DateTimeField('آخر تحديث للكلفة', null=True, blank=True)
    cost_updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='updated_product_costs', verbose_name='محدّث الكلفة')
    track_margin = models.BooleanField('تتبع الهامش', default=True)
    metadata = models.JSONField(default=dict, blank=True)

    @property
    def prep_station(self):
        return self.prep_station_ref

    @prep_station.setter
    def prep_station(self, value):
        self.prep_station_ref = value

    def infer_requires_preparation(self):
        return self.requires_preparation or self.product_type in {self.ProductType.FOOD, self.ProductType.DRINK} or self.item_type in {self.ItemType.FOOD, self.ItemType.BEVERAGE}

    def __str__(self):
        return _arabic_first(self, 'name_ar', 'name_en', fallback=str(self.public_code)[:8])


class CancellationReason(models.TextChoices):
    CUSTOMER_CHANGED_MIND = 'customer_changed_mind', 'غيّر الزبون رأيه'
    ITEM_UNAVAILABLE = 'item_unavailable', 'المنتج غير متوفر'
    STAFF_MISTAKE = 'staff_mistake', 'خطأ من الموظف'
    DUPLICATE_ORDER = 'duplicate_order', 'طلب مكرر'
    QUALITY_ISSUE = 'quality_issue', 'مشكلة جودة'
    MANAGER_DECISION = 'manager_decision', 'قرار المدير'
    OTHER = 'other', 'سبب آخر'


class HubVisit(TimeStampedModel, PublicCodeModel):
    """Operational umbrella for a party's visit; never a financial ledger."""

    class Status(models.TextChoices):
        OPEN = 'open', 'مفتوحة'
        CLOSED = 'closed', 'مغلقة'

    table = models.ForeignKey(TableArea, on_delete=models.PROTECT, related_name='visits', null=True, blank=True)
    member = models.ForeignKey('Member', on_delete=models.PROTECT, related_name='visits', null=True, blank=True)
    guest_name = models.CharField(max_length=120, blank=True)
    guest_phone = models.CharField(max_length=30, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN, db_index=True)
    opened_at = models.DateTimeField(default=timezone.now)
    closed_at = models.DateTimeField(null=True, blank=True)
    last_activity_at = models.DateTimeField(default=timezone.now)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, related_name='created_hub_visits', null=True, blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ['-last_activity_at', '-id']

    @property
    def display_number(self):
        return f'#{self.pk}' if self.pk else '#—'

    @property
    def active_orders(self):
        return self.orders.exclude(status=Order.Status.CANCELLED)

    @property
    def gross_syp(self):
        return sum(order.total_syp for order in self.active_orders)

    @property
    def paid_syp(self):
        return sum(order.paid_syp for order in self.active_orders)

    @property
    def remaining_syp(self):
        return sum(order.remaining_syp for order in self.active_orders)

    def __str__(self):
        return f'جلسة {self.display_number}'


class HubVisitBrowserCredential(TimeStampedModel):
    class FastInternetApproval(models.TextChoices):
        NOT_REQUESTED = 'not_requested', 'لم يُطلب'
        PENDING = 'pending', 'بانتظار موافقة الموظف'
        APPROVED = 'approved', 'موافق عليه'
        REJECTED = 'rejected', 'لم تتم الموافقة'
        EXPIRED = 'expired', 'انتهت مهلة الموافقة'

    visit = models.ForeignKey(HubVisit, on_delete=models.CASCADE, related_name='browser_credentials')
    token_hash = models.CharField(max_length=64, unique=True, editable=False)
    last_seen_at = models.DateTimeField(default=timezone.now)
    revoked_at = models.DateTimeField(null=True, blank=True)
    fast_internet_approval = models.CharField(max_length=16, choices=FastInternetApproval.choices, default=FastInternetApproval.NOT_REQUESTED, db_default=FastInternetApproval.NOT_REQUESTED)
    fast_internet_requested_at = models.DateTimeField(null=True, blank=True)
    fast_internet_reviewed_at = models.DateTimeField(null=True, blank=True)
    fast_internet_reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='reviewed_fast_internet_devices')

    class Meta:
        indexes = [models.Index(fields=['token_hash', 'revoked_at'])]

    def __str__(self):
        return f'{self.visit} — {"revoked" if self.revoked_at else "active"}'


class Order(TimeStampedModel, PublicCodeModel):
    class EntrySource(models.TextChoices):
        UNKNOWN = 'unknown', 'غير موثق'
        STAFF_POS = 'staff_pos', 'نقطة البيع (الموظف)'
        PUBLIC_MENU = 'public_menu', 'طلب ذاتي من القائمة'
        SYSTEM = 'system', 'إنشاء آلي'

    class RecipientKind(models.TextChoices):
        CUSTOMER = 'customer', 'زبون'
        NEIGHBOR = 'neighbor', 'جار هَبّ'
        STAFF = 'staff', 'أحد أفراد الفريق'

    class ServiceMode(models.TextChoices):
        DINE_IN = 'dine_in', 'طلب عام داخل المكان'
        TABLE = 'table', 'طلب طاولة'
        TAKEAWAY = 'takeaway', 'تيك أواي'

    class FulfillmentMode(models.TextChoices):
        INSIDE_SPACE = 'inside_space_general', 'طلب عام داخل المكان'
        TABLE = 'table', 'طاولة'
        DELIVERY = 'delivery', 'توصيل'
        TAKEAWAY = 'takeaway', 'تيك أواي'

    class DeliveryStatus(models.TextChoices):
        NOT_APPLICABLE = 'not_applicable', 'غير قابل للتطبيق'
        NEW = 'new', 'جديد'
        CONFIRMED = 'confirmed', 'مؤكد'
        PREPARING = 'preparing', 'قيد التحضير'
        READY_FOR_DELIVERY = 'ready_for_delivery', 'جاهز للتوصيل'
        OUT_FOR_DELIVERY = 'out_for_delivery', 'خرج للتوصيل'
        DELIVERED = 'delivered', 'تم التسليم'
        CANCELLED = 'cancelled', 'ملغى'

    class Status(models.TextChoices):
        NEW = 'new', 'جديد'
        ACCEPTED = 'accepted', 'مقبول'
        PREPARING = 'preparing', 'قيد التحضير'
        READY = 'ready', 'جاهز'
        SERVED = 'served', 'تم التقديم'
        CANCELLED = 'cancelled', 'ملغى'

    STATUS_TRANSITIONS = {
        Status.NEW: frozenset({Status.ACCEPTED, Status.CANCELLED}),
        Status.ACCEPTED: frozenset({Status.PREPARING, Status.CANCELLED}),
        Status.PREPARING: frozenset({Status.READY, Status.CANCELLED}),
        Status.READY: frozenset({Status.SERVED, Status.CANCELLED}),
        Status.SERVED: frozenset(), Status.CANCELLED: frozenset(),
    }
    STATUS_CORRECTIONS = {
        Status.SERVED: frozenset({Status.READY}),
        Status.CANCELLED: frozenset({Status.NEW, Status.ACCEPTED, Status.PREPARING, Status.READY}),
    }
    DELIVERY_TRANSITIONS = {
        DeliveryStatus.NEW: frozenset({DeliveryStatus.CONFIRMED, DeliveryStatus.CANCELLED}),
        DeliveryStatus.CONFIRMED: frozenset({DeliveryStatus.PREPARING, DeliveryStatus.CANCELLED}),
        DeliveryStatus.PREPARING: frozenset({DeliveryStatus.READY_FOR_DELIVERY, DeliveryStatus.CANCELLED}),
        DeliveryStatus.READY_FOR_DELIVERY: frozenset({DeliveryStatus.OUT_FOR_DELIVERY, DeliveryStatus.CANCELLED}),
        DeliveryStatus.OUT_FOR_DELIVERY: frozenset({DeliveryStatus.DELIVERED, DeliveryStatus.CANCELLED}),
        DeliveryStatus.DELIVERED: frozenset(), DeliveryStatus.CANCELLED: frozenset(),
    }
    DELIVERY_CORRECTIONS = {
        DeliveryStatus.DELIVERED: frozenset({DeliveryStatus.OUT_FOR_DELIVERY}),
        DeliveryStatus.CANCELLED: frozenset({DeliveryStatus.NEW, DeliveryStatus.CONFIRMED, DeliveryStatus.PREPARING, DeliveryStatus.READY_FOR_DELIVERY, DeliveryStatus.OUT_FOR_DELIVERY}),
    }

    # Informational attribution only. Neither field applies discounts or changes settlement.
    entered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='entered_orders',
    )
    entry_source = models.CharField(
        max_length=20, choices=EntrySource.choices, default=EntrySource.UNKNOWN,
        db_default=EntrySource.UNKNOWN,
    )
    recipient_kind = models.CharField(
        max_length=12, choices=RecipientKind.choices, default=RecipientKind.CUSTOMER,
        db_default=RecipientKind.CUSTOMER,
    )
    recipient_note = models.CharField(max_length=120, blank=True)
    table = models.ForeignKey(TableArea, on_delete=models.PROTECT, related_name='orders', null=True, blank=True)
    visit = models.ForeignKey(HubVisit, on_delete=models.SET_NULL, related_name='orders', null=True, blank=True)
    member = models.ForeignKey('Member', on_delete=models.PROTECT, related_name='orders', null=True, blank=True)
    service_mode = models.CharField(max_length=20, choices=ServiceMode.choices, default=ServiceMode.DINE_IN)
    fulfillment_mode = models.CharField(max_length=20, choices=FulfillmentMode.choices, default=FulfillmentMode.INSIDE_SPACE, verbose_name='وضع الاستلام/التنفيذ')
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.NEW)
    notes = models.TextField(blank=True)
    delivery_customer_name = models.CharField(max_length=120, blank=True, verbose_name='اسم زبون التوصيل')
    delivery_phone = models.CharField(max_length=40, blank=True, verbose_name='رقم هاتف التوصيل')
    delivery_address = models.TextField(blank=True, verbose_name='عنوان التوصيل')
    delivery_area = models.CharField(max_length=120, blank=True, verbose_name='منطقة التوصيل')
    delivery_landmark = models.CharField(max_length=160, blank=True, verbose_name='علامة قريبة')
    delivery_notes = models.TextField(blank=True, verbose_name='ملاحظات التوصيل')
    delivery_fee_syp = models.PositiveIntegerField(default=0, verbose_name='رسوم التوصيل')
    delivery_eta_minutes = models.PositiveIntegerField(null=True, blank=True, verbose_name='زمن التوصيل المتوقع بالدقائق')
    delivery_status = models.CharField(max_length=30, choices=DeliveryStatus.choices, default=DeliveryStatus.NOT_APPLICABLE, verbose_name='حالة التوصيل')
    cancellation_reason = models.CharField(max_length=30, choices=CancellationReason.choices, blank=True, verbose_name='سبب الإلغاء')
    cancellation_notes = models.TextField(blank=True, verbose_name='ملاحظات الإلغاء')
    cancelled_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='cancelled_orders', verbose_name='ألغاه')
    cancelled_at = models.DateTimeField(null=True, blank=True, verbose_name='وقت الإلغاء')
    assigned_driver_name = models.CharField(max_length=120, blank=True, verbose_name='اسم السائق')
    assigned_driver_phone = models.CharField(max_length=30, blank=True, verbose_name='هاتف السائق')
    assigned_to = models.CharField(max_length=120, blank=True, verbose_name='مكلف بالتوصيل')
    delivery_created_at = models.DateTimeField(null=True, blank=True, verbose_name='وقت إنشاء التوصيل')
    delivery_confirmed_at = models.DateTimeField(null=True, blank=True, verbose_name='وقت تأكيد التوصيل')
    delivery_out_at = models.DateTimeField(null=True, blank=True, verbose_name='وقت الخروج للتوصيل')
    delivery_delivered_at = models.DateTimeField(null=True, blank=True, verbose_name='وقت تسليم التوصيل')
    delivery_cancelled_at = models.DateTimeField(null=True, blank=True, verbose_name='وقت إلغاء التوصيل')

    @staticmethod
    def _correction_authorized(actor):
        return bool(getattr(actor, 'is_active', False) and (getattr(actor, 'is_superuser', False) or getattr(actor, 'role', '') == 'admin'))

    @classmethod
    def transition_status(cls, order_id, *, actor, new_status, cancellation_reason='', cancellation_notes=''):
        return cls._change_state(order_id, actor=actor, field='status', new_status=new_status, reason=cancellation_reason, notes=cancellation_notes, correction=False)

    @classmethod
    def correct_status(cls, order_id, *, actor, new_status, reason):
        return cls._change_state(order_id, actor=actor, field='status', new_status=new_status, reason=reason, correction=True)

    @classmethod
    def transition_delivery_status(cls, order_id, *, actor, new_status, cancellation_reason='', cancellation_notes=''):
        return cls._change_state(order_id, actor=actor, field='delivery_status', new_status=new_status, reason=cancellation_reason, notes=cancellation_notes, correction=False)

    @classmethod
    def correct_delivery_status(cls, order_id, *, actor, new_status, reason):
        return cls._change_state(order_id, actor=actor, field='delivery_status', new_status=new_status, reason=reason, correction=True)

    @classmethod
    def _change_state(cls, order_id, *, actor, field, new_status, reason, correction, notes=''):
        """Perform the validation, locked mutation, timestamp cleanup, and audit atomically."""
        maps = (cls.STATUS_CORRECTIONS if correction else cls.STATUS_TRANSITIONS) if field == 'status' else (cls.DELIVERY_CORRECTIONS if correction else cls.DELIVERY_TRANSITIONS)
        with transaction.atomic():
            order = cls.objects.select_for_update().get(pk=order_id)
            old_status = getattr(order, field)
            if field == 'status' and new_status == cls.Status.CANCELLED and order.consumptions.exists():
                raise ValidationError('الطلب مرتبط باستهلاك أو ضيافة مسجلين. يلزم إجراء عكس موثق قبل إلغاء الطلب.')
            if new_status not in maps.get(old_status, ()):
                raise ValidationError({field: f'Transition from {old_status} to {new_status} is not permitted.'})
            reason = (reason or '').strip()
            if correction and (not cls._correction_authorized(actor) or not reason):
                raise ValidationError({'reason': 'A correction requires an administrator and a reason.'})
            now = timezone.now()
            update_fields = [field, 'updated_at']
            setattr(order, field, new_status)
            if field == 'status':
                if new_status == cls.Status.CANCELLED:
                    if reason not in CancellationReason.values:
                        raise ValidationError({'cancellation_reason': 'A valid cancellation reason is required.'})
                    order.cancellation_reason, order.cancellation_notes = reason, (notes or '').strip()
                    order.cancelled_by, order.cancelled_at = actor, now
                    update_fields += ['cancellation_reason', 'cancellation_notes', 'cancelled_by', 'cancelled_at']
                elif old_status == cls.Status.CANCELLED:
                    order.cancellation_reason = order.cancellation_notes = ''
                    order.cancelled_by = order.cancelled_at = None
                    update_fields += ['cancellation_reason', 'cancellation_notes', 'cancelled_by', 'cancelled_at']
            else:
                stamp_fields = {cls.DeliveryStatus.CONFIRMED: 'delivery_confirmed_at', cls.DeliveryStatus.OUT_FOR_DELIVERY: 'delivery_out_at', cls.DeliveryStatus.DELIVERED: 'delivery_delivered_at', cls.DeliveryStatus.CANCELLED: 'delivery_cancelled_at'}
                if new_status == cls.DeliveryStatus.CANCELLED:
                    if reason not in CancellationReason.values:
                        raise ValidationError({'cancellation_reason': 'A valid cancellation reason is required.'})
                    order.cancellation_reason, order.cancellation_notes = reason, (notes or '').strip()
                    order.cancelled_by = actor
                    update_fields += ['cancellation_reason', 'cancellation_notes', 'cancelled_by']
                if new_status in stamp_fields:
                    setattr(order, stamp_fields[new_status], now); update_fields.append(stamp_fields[new_status])
                if old_status in (cls.DeliveryStatus.DELIVERED, cls.DeliveryStatus.CANCELLED) and correction:
                    stale = 'delivery_delivered_at' if old_status == cls.DeliveryStatus.DELIVERED else 'delivery_cancelled_at'
                    setattr(order, stale, None); update_fields.append(stale)
                    if old_status == cls.DeliveryStatus.CANCELLED and order.status != cls.Status.CANCELLED:
                        order.cancellation_reason = order.cancellation_notes = ''
                        order.cancelled_by = None
                        update_fields += ['cancellation_reason', 'cancellation_notes', 'cancelled_by']
            order.save(update_fields=update_fields)
            AuditEvent.objects.create(actor=actor, action=f'order_{field}_{"correction" if correction else "transition"}', source=order,
                                      before_snapshot={field: old_status}, after_snapshot={field: new_status, 'reason': reason}, channel='staff')
            return order

    @property
    def allowed_status_transitions(self):
        return self.STATUS_TRANSITIONS.get(self.status, frozenset())

    @property
    def allowed_delivery_transitions(self):
        return self.DELIVERY_TRANSITIONS.get(self.delivery_status, frozenset())

    @property
    def display_number(self):
        if self.pk:
            return f'#{self.pk:05d}'
        return f'#{str(self.public_code)[:8].upper()}'

    @property
    def table_display_name(self):
        if not self.table_id:
            return ''
        return self.table.display_name

    @property
    def table_room_display_name(self):
        if not self.table_id or not self.table.room_id:
            return ''
        return self.table.room_display_name

    @property
    def location_label(self):
        if self.fulfillment_mode == self.FulfillmentMode.TABLE or self.table_id:
            return f'الطاولة: {self.table_display_name}' if self.table_id else 'طاولة'
        if self.fulfillment_mode == self.FulfillmentMode.DELIVERY:
            return 'توصيل'
        if self.fulfillment_mode == self.FulfillmentMode.TAKEAWAY or self.service_mode == self.ServiceMode.TAKEAWAY:
            return 'تيك أواي'
        return 'طلب داخل المكان'

    @property
    def location_detail(self):
        if self.table_id and self.table_room_display_name:
            return f'المساحة: {self.table_room_display_name}'
        if self.is_delivery and self.delivery_area:
            return self.delivery_area
        return ''

    def get_fulfillment_label(self):
        if self.is_table_order and self.table_id:
            return f'الطاولة: {self.table_display_name}'
        return self.FulfillmentMode(self.fulfillment_mode).label if self.fulfillment_mode in self.FulfillmentMode.values else 'طلب داخل المكان'

    @property
    def is_delivery(self):
        return self.fulfillment_mode == self.FulfillmentMode.DELIVERY

    @property
    def is_table_order(self):
        return self.fulfillment_mode == self.FulfillmentMode.TABLE or bool(self.table_id)

    @property
    def delivery_fee_display(self):
        return f'{max(self.delivery_fee_syp or 0, 0)} ل.س'

    @property
    def subtotal_syp(self):
        total = 0
        for item in self.items.all():
            line_total = item.line_total_syp_snapshot
            if line_total is None:
                line_total = item.quantity * item.unit_price_syp_snapshot
            total += line_total
        return max(total, 0)

    @property
    def discount_syp(self):
        return min(sum(d.amount_syp for d in self.discounts.all() if d.is_active), self.subtotal_syp + self.service_fee_syp + self.delivery_fee_syp)

    @property
    def service_fee_syp(self):
        return 0

    @property
    def total_syp(self):
        return max(self.subtotal_syp + self.service_fee_syp + max(self.delivery_fee_syp or 0, 0) - self.discount_syp, 0)

    @property
    def total_with_delivery_syp(self):
        return self.total_syp

    @property
    def paid_syp(self):
        return sum(payment.amount_syp for payment in self.payments.all() if payment.counts_toward_balance)

    @property
    def remaining_syp(self):
        return max(self.total_syp - self.paid_syp, 0)

    @property
    def payment_status(self):
        if self.status == self.Status.CANCELLED:
            return 'cancelled'
        if self.paid_syp <= 0:
            return 'unpaid'
        if self.remaining_syp > 0:
            return 'partially_paid'
        return 'paid'

    def __str__(self):
        return self.display_number


class OrderItem(TimeStampedModel):
    class PrepStatus(models.TextChoices):
        NEW = 'new', 'جديد'
        SENT = 'sent', 'مرسل للتحضير'
        ACCEPTED = 'accepted', 'تم الاستلام'
        PREPARING = 'preparing', 'قيد التحضير'
        READY = 'ready', 'جاهز'
        SERVED = 'served', 'تم التسليم'
        CANCELLED = 'cancelled', 'ملغى'
        NO_PREP = 'no_prep', 'لا يحتاج تحضير'
        PENDING = 'pending', 'جديد'

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name='items')
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name='order_items')
    quantity = models.PositiveIntegerField(default=1)
    product_name_ar_snapshot = models.CharField(max_length=120)
    product_name_en_snapshot = models.CharField(max_length=120, blank=True)
    unit_price_syp_snapshot = models.PositiveIntegerField()
    selected_options_snapshot = models.JSONField(default=list, blank=True)
    item_note = models.TextField(blank=True)
    line_total_syp_snapshot = models.IntegerField(null=True, blank=True)
    estimated_unit_cost_syp_snapshot = models.PositiveIntegerField('كلفة الوحدة التقديرية وقت البيع', null=True, blank=True)
    estimated_line_cost_syp_snapshot = models.PositiveIntegerField('الكلفة التقديرية للسطر وقت البيع', null=True, blank=True)
    estimated_line_margin_syp_snapshot = models.IntegerField('الهامش التقديري للسطر وقت البيع', null=True, blank=True)
    prep_station = models.ForeignKey('catalog.PrepStation', on_delete=models.SET_NULL, null=True, blank=True, related_name='order_items', verbose_name='محطة التحضير')
    prep_status = models.CharField(max_length=20, choices=PrepStatus.choices, default=PrepStatus.NEW)
    cancellation_reason = models.CharField(max_length=30, choices=CancellationReason.choices, blank=True, verbose_name='سبب الإلغاء')
    cancellation_notes = models.TextField(blank=True, verbose_name='ملاحظات الإلغاء')
    stock_deducted = models.BooleanField('تم خصم المخزون', default=False)
    stock_deducted_at = models.DateTimeField('وقت خصم المخزون', null=True, blank=True)
    stock_deduction_error = models.TextField('خطأ في خصم المخزون', blank=True)

    def assign_prep_defaults(self):
        requires_prep = self.product.infer_requires_preparation() if self.product_id else True
        if not requires_prep:
            self.prep_status = self.PrepStatus.NO_PREP
            return
        if not self.prep_station_id and self.product_id:
            self.prep_station = self.product.prep_station_ref
            if self.prep_station is None and requires_prep:
                from catalog.models import PrepStation
                self.prep_station = (
                    PrepStation.objects.filter(code='general', is_active=True).first()
                    or PrepStation.objects.filter(station_type='general', is_active=True).first()
                )
        if self.prep_status in {'', self.PrepStatus.NO_PREP}:
            self.prep_status = self.PrepStatus.NEW

    @property
    def prep_station_label(self):
        if self.prep_station_id:
            return self.prep_station.name_ar or self.prep_station.name_en or 'عام'
        if self.product_id and self.product.prep_station_ref_id:
            return self.product.prep_station_ref.name_ar or self.product.prep_station_ref.name_en or 'عام'
        return 'عام'

    def save(self, *args, **kwargs):
        if self.product_id and (not self.prep_station_id or not self.prep_status):
            self.assign_prep_defaults()
        if self.product_id and self.estimated_unit_cost_syp_snapshot is None:
            unit_cost = getattr(self.product, 'estimated_unit_cost_syp', None)
            if unit_cost is not None:
                self.estimated_unit_cost_syp_snapshot = unit_cost
        if self.estimated_unit_cost_syp_snapshot is not None and self.estimated_line_cost_syp_snapshot is None:
            self.estimated_line_cost_syp_snapshot = self.quantity * self.estimated_unit_cost_syp_snapshot
        if self.estimated_line_cost_syp_snapshot is not None and self.estimated_line_margin_syp_snapshot is None:
            line_total = self.line_total_syp_snapshot if self.line_total_syp_snapshot is not None else self.quantity * self.unit_price_syp_snapshot
            self.estimated_line_margin_syp_snapshot = line_total - self.estimated_line_cost_syp_snapshot
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.product_name_ar_snapshot} × {self.quantity} — {self.order.display_number}'




class NotificationEvent(TimeStampedModel):
    class EventType(models.TextChoices):
        NEW_ORDER = 'new_order', 'طلب جديد'
        ORDER_EDITED = 'order_edited', 'تم تعديل الطلب'
        ORDER_CANCELLED = 'order_cancelled', 'تم إلغاء الطلب'
        NEW_PREP_ITEM = 'new_prep_item', 'عنصر جديد للتحضير'
        PREP_ITEM_READY = 'prep_item_ready', 'عنصر جاهز'
        PREP_ITEM_CANCELLED = 'prep_item_cancelled', 'تم إلغاء عنصر'
        PAYMENT_PENDING = 'payment_pending', 'الدفع بانتظار الكاشير'
        PARTIAL_PAYMENT_REQUESTED = 'partial_payment_requested', 'دفع جزئي يحتاج موافقة'
        DISCOUNT_ADDED = 'discount_added', 'تمت إضافة خصم'
        MANAGER_APPROVAL_NEEDED = 'manager_approval_needed', 'مطلوب موافقة المدير'
        CLOSE_DAY_FINALIZED = 'close_day_finalized', 'تم إغلاق اليوم'
        GUEST_WIFI_DAILY_PIN = 'guest_wifi_daily_pin', 'رمز إنترنت الزوار اليومي'
        OPERATIONAL_REMINDER = 'operational_reminder', 'تذكير تشغيلي'
        DELIVERY_ORDER_CREATED = 'delivery_order_created', 'طلب توصيل جديد'

    event_type = models.CharField(max_length=40, choices=EventType.choices)
    title_ar = models.CharField(max_length=160)
    message_ar = models.TextField(blank=True)
    order = models.ForeignKey('Order', on_delete=models.SET_NULL, null=True, blank=True, related_name='notification_events')
    order_item = models.ForeignKey('OrderItem', on_delete=models.SET_NULL, null=True, blank=True, related_name='notification_events')
    target_station = models.ForeignKey('catalog.PrepStation', on_delete=models.SET_NULL, null=True, blank=True, related_name='notification_events')
    target_role = models.CharField(max_length=30, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='created_notification_events')
    expires_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    duty_routing_business_date = models.DateField(null=True, blank=True, db_index=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['event_type', 'created_at']), models.Index(fields=['target_role', 'created_at'])]

    def __str__(self):
        order = f' {self.order.display_number}' if self.order_id else ''
        return f'{self.title_ar}{order}'


class NotificationRecipient(TimeStampedModel):
    notification_event = models.ForeignKey(NotificationEvent, on_delete=models.CASCADE, related_name='recipients')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True, blank=True, related_name='notification_recipients')
    role = models.CharField(max_length=30, blank=True)
    station = models.ForeignKey('catalog.PrepStation', on_delete=models.SET_NULL, null=True, blank=True, related_name='notification_recipients')
    is_read = models.BooleanField(default=False)
    read_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['user', 'is_read', 'created_at']), models.Index(fields=['role', 'is_read', 'created_at'])]

    def __str__(self):
        return str(self.notification_event)


class NotificationReadReceipt(models.Model):
    """One staff user's read state for an existing notification recipient.

    Shared role recipients and directly addressed recipients remain immutable
    delivery/audience records. Their legacy is_read flag is honored for history,
    but new reads are recorded here without affecting anyone else.
    """

    notification_recipient = models.ForeignKey(
        NotificationRecipient, on_delete=models.CASCADE, related_name='user_read_receipts'
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='notification_read_receipts'
    )
    read_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['notification_recipient', 'user'],
                name='unique_notification_user_read_receipt',
            ),
        ]


class NotificationPreference(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='notification_preference')
    enable_sound = models.BooleanField(default=True)
    enable_browser_notifications = models.BooleanField(default=False)
    notify_new_orders = models.BooleanField(default=True)
    notify_prep_items = models.BooleanField(default=True)
    notify_payment_alerts = models.BooleanField(default=True)
    notify_manager_approvals = models.BooleanField(default=True)
    notify_daily_close = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'تنبيهات {self.user}'


class PushSubscription(TimeStampedModel):
    """A browser push subscription owned by one authenticated staff user.

    The endpoint and encryption keys are delivery credentials. Administrative
    surfaces deliberately identify subscriptions by their digest and device
    label rather than displaying those credentials.
    """

    class Provider(models.TextChoices):
        WEBPUSH = 'webpush', 'Web Push'

    class PermissionState(models.TextChoices):
        GRANTED = 'granted', 'Granted'
        PROMPT = 'prompt', 'Prompt'
        DENIED = 'denied', 'Denied'

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='push_subscriptions',
    )
    provider = models.CharField(
        max_length=20,
        choices=Provider.choices,
        default=Provider.WEBPUSH,
    )
    endpoint = models.TextField()
    endpoint_hash = models.CharField(max_length=64, unique=True, editable=False)
    p256dh = models.TextField()
    auth_secret = models.TextField()
    device_label = models.CharField(max_length=80, blank=True)
    user_agent = models.CharField(max_length=255, blank=True)
    permission_state = models.CharField(
        max_length=16,
        choices=PermissionState.choices,
        default=PermissionState.GRANTED,
    )
    is_active = models.BooleanField(default=True)
    last_seen_at = models.DateTimeField(default=timezone.now)
    revoked_at = models.DateTimeField(null=True, blank=True)
    failure_count = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['-last_seen_at', '-created_at']
        indexes = [
            models.Index(fields=['user', 'is_active', 'last_seen_at']),
            models.Index(fields=['provider', 'is_active']),
        ]

    def clean(self):
        super().clean()
        self.endpoint = (self.endpoint or '').strip()
        self.p256dh = (self.p256dh or '').strip()
        self.auth_secret = (self.auth_secret or '').strip()
        if self.provider == self.Provider.WEBPUSH:
            if not self.endpoint.startswith('https://'):
                raise ValidationError({'endpoint': 'Web Push endpoints must use HTTPS.'})
            if not self.p256dh:
                raise ValidationError({'p256dh': 'A Web Push encryption key is required.'})
            if not self.auth_secret:
                raise ValidationError({'auth_secret': 'A Web Push authentication secret is required.'})

    def save(self, *args, **kwargs):
        self.endpoint = (self.endpoint or '').strip()
        if not self.endpoint:
            raise ValidationError({'endpoint': 'A Web Push endpoint is required.'})
        self.endpoint_hash = hashlib.sha256(self.endpoint.encode('utf-8')).hexdigest()
        if kwargs.get('update_fields') and 'endpoint' in kwargs['update_fields']:
            kwargs['update_fields'] = set(kwargs['update_fields']) | {'endpoint_hash'}
        super().save(*args, **kwargs)

    def revoke(self):
        self.is_active = False
        self.revoked_at = timezone.now()
        self.save(update_fields=(
            'is_active', 'revoked_at', 'updated_at',
        ))

    def __str__(self):
        label = self.device_label or self.endpoint_hash[:12]
        return f'{self.user} — {label}'


class NotificationLog(TimeStampedModel):
    class Channel(models.TextChoices):
        SYSTEM = 'system', 'System'
        SOUND = 'sound', 'Sound'
        BROWSER = 'browser', 'Browser'
        TELEGRAM = 'telegram', 'Telegram'
        WHATSAPP = 'whatsapp', 'WhatsApp'
        SMS = 'sms', 'SMS'

    class Status(models.TextChoices):
        PENDING = 'pending', 'Pending'
        SENT = 'sent', 'Sent'
        FAILED = 'failed', 'Failed'
        SKIPPED = 'skipped', 'Skipped'

    notification_event = models.ForeignKey(NotificationEvent, on_delete=models.CASCADE, related_name='logs')
    channel = models.CharField(max_length=20, choices=Channel.choices, default=Channel.SYSTEM)
    push_subscription = models.ForeignKey(
        PushSubscription,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='notification_logs',
    )
    recipient_user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='notification_logs')
    recipient_role = models.CharField(max_length=30, blank=True)
    recipient_station = models.ForeignKey('catalog.PrepStation', on_delete=models.SET_NULL, null=True, blank=True, related_name='notification_logs')
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    error_message = models.TextField(blank=True)
    error_code = models.CharField(max_length=80, blank=True)
    provider = models.CharField(max_length=20, blank=True)
    provider_message_id = models.CharField(max_length=255, blank=True)
    attempt_count = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    dedupe_key = models.CharField(max_length=255, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['channel', 'status', 'next_attempt_at']),
            models.Index(fields=['push_subscription', 'created_at']),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['push_subscription', 'channel', 'dedupe_key'],
                condition=Q(push_subscription__isnull=False) & ~Q(dedupe_key=''),
                name='uniq_push_delivery_dedupe',
            ),
        ]

    def __str__(self):
        return f'{self.notification_event} — {self.channel} — {self.status}'


class Payment(TimeStampedModel, PublicCodeModel):
    class Method(models.TextChoices):
        CASH = 'cash', 'نقداً'
        MANUAL_TRANSFER = 'manual_transfer', 'تحويل يدوي'
        UNPAID = 'unpaid', 'غير مدفوع'
        FREE = 'free', 'ضيافة'
        MEMBER_DISCOUNT = 'member_discount', 'خصم عضو'

    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name='payments')
    amount_syp = models.PositiveIntegerField()
    method = models.CharField(max_length=30, choices=Method.choices, default=Method.UNPAID)
    notes = models.TextField(blank=True, verbose_name='ملاحظات الدفع')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='created_payments')
    is_active = models.BooleanField(default=True)
    is_reversed = models.BooleanField(default=False)
    reversal_reason = models.CharField(max_length=30, choices=CancellationReason.choices, blank=True, verbose_name='سبب عكس الدفعة')
    reversed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='reversed_payments')
    reversed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(amount_syp__gt=0), name='payment_amount_positive', violation_error_message='مبلغ الدفعة يجب أن يكون موجباً.'),
            models.CheckConstraint(condition=Q(method__in=['cash', 'manual_transfer', 'unpaid', 'free', 'member_discount']), name='payment_method_valid', violation_error_message='طريقة الدفع غير صالحة.'),
            models.CheckConstraint(
                condition=(Q(is_reversed=False, reversed_at__isnull=True, reversed_by__isnull=True, reversal_reason='') |
                           Q(is_reversed=True, is_active=False, reversed_at__isnull=False, reversal_reason__gt='')),
                name='payment_reversal_fields_consistent',
                violation_error_message='حقول عكس الدفعة غير متناسقة.',
            ),
        ]

    @property
    def counts_toward_balance(self):
        return self.is_active and not self.is_reversed and self.method != self.Method.UNPAID

    @property
    def counts_toward_balance(self):
        return self.is_active and not self.is_reversed and self.method != self.Method.UNPAID

    @property
    def counts_toward_balance(self):
        return self.is_active and not self.is_reversed and self.method != self.Method.UNPAID

    def clean(self):
        super().clean()
        if not self.order_id or self.method == self.Method.UNPAID or self.is_reversed or not self.is_active:
            return
        paid_qs = self.order.payments.filter(is_active=True, is_reversed=False).exclude(method=self.Method.UNPAID)
        if self.pk:
            paid_qs = paid_qs.exclude(pk=self.pk)
        paid_before = sum(payment.amount_syp for payment in paid_qs)
        remaining = max(self.order.total_syp - paid_before, 0)
        if self.amount_syp > remaining:
            raise ValidationError({'amount_syp': 'المبلغ لا يجوز أن يتجاوز المتبقي.'})

    def __str__(self):
        return f'{self.order.display_number} — {self.get_method_display()} — {self.amount_syp} ل.س'


class OrderDiscount(TimeStampedModel):
    class DiscountType(models.TextChoices):
        FIXED = 'fixed', 'مبلغ ثابت'
        PERCENTAGE = 'percentage', 'نسبة مئوية'
        COMP = 'comp', 'ضيافة'
        CORRECTION = 'correction', 'تصحيح'
        MEMBER = 'member', 'عضو'

    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name='discounts')
    discount_type = models.CharField(max_length=20, choices=DiscountType.choices, default=DiscountType.FIXED, verbose_name='نوع الخصم')
    amount_syp = models.PositiveIntegerField(verbose_name='الخصم')
    percent = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0), MaxValueValidator(100)], verbose_name='النسبة')
    reason = models.CharField(max_length=255, verbose_name='سبب الخصم')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='created_order_discounts')
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='approved_order_discounts', verbose_name='موافقة المدير')
    notes = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    def clean(self):
        if not (self.reason or '').strip():
            raise ValidationError({'reason': 'سبب الخصم مطلوب.'})
        if self.amount_syp < 0:
            raise ValidationError({'amount_syp': 'الخصم لا يمكن أن يكون سالباً.'})
        base = self.order.subtotal_syp + self.order.service_fee_syp + max(self.order.delivery_fee_syp or 0, 0) if self.order_id else 0
        existing = 0
        if self.order_id:
            qs = self.order.discounts.filter(is_active=True)
            if self.pk:
                qs = qs.exclude(pk=self.pk)
            existing = sum(d.amount_syp for d in qs)
        if self.amount_syp + existing > base:
            raise ValidationError({'amount_syp': 'الخصم لا يجوز أن يجعل المجموع سالباً.'})

    def __str__(self):
        return f'{self.order.display_number} — {self.amount_syp} ل.س'

class OrderConsumption(TimeStampedModel):
    """Categorized non-cash consumption of an existing POS item.

    The accompanying order discount reduces the amount due; the consumption
    category is *not* itself an accounting journal or settlement.
    """

    class Category(models.TextChoices):
        HUB_HOSPITALITY = 'hub_hospitality', 'ضيافة هَب'
        OWNER_PERSONAL = 'owner_personal', 'استخدام شخصي للمالك'

    class OwnerTreatment(models.TextChoices):
        DRAW_PROPOSED = 'draw_proposed', 'سحب شخصي (بانتظار سياسة التسوية)'
        REIMBURSE_PROPOSED = 'reimburse_proposed', 'تعويض لاحق (بانتظار سياسة التسوية)'

    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name='consumptions')
    order_item = models.ForeignKey(OrderItem, on_delete=models.PROTECT, related_name='consumptions')
    discount = models.OneToOneField(OrderDiscount, on_delete=models.PROTECT, related_name='consumption_record')
    category = models.CharField(max_length=24, choices=Category.choices)
    owner_treatment = models.CharField(max_length=24, choices=OwnerTreatment.choices, blank=True)
    quantity = models.PositiveIntegerField()
    retail_value_syp = models.PositiveIntegerField()
    estimated_cost_syp = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    reason = models.CharField(max_length=255)
    beneficiary_note = models.CharField(max_length=120, blank=True)
    business_date = models.DateField()
    request_key = models.CharField(max_length=100, unique=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, related_name='recorded_order_consumptions')
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                    null=True, related_name='approved_order_consumptions')

    class Meta:
        ordering = ['-business_date', '-created_at']
        constraints = [
            models.CheckConstraint(condition=Q(quantity__gt=0), name='order_consumption_qty_positive'),
            models.CheckConstraint(condition=Q(retail_value_syp__gt=0), name='order_consumption_retail_positive'),
        ]

    def clean(self):
        super().clean()
        if self.order_item_id and self.order_id and self.order_item.order_id != self.order_id:
            raise ValidationError('البند لا ينتمي إلى الطلب المحدد.')
        if self.discount_id and self.order_id and self.discount.order_id != self.order_id:
            raise ValidationError('خصم الضيافة لا ينتمي إلى الطلب المحدد.')
        if self.category == self.Category.OWNER_PERSONAL and not self.owner_treatment:
            raise ValidationError('حدد نية التسوية للاستخدام الشخصي.')
        if self.category != self.Category.OWNER_PERSONAL and self.owner_treatment:
            raise ValidationError('التسوية الشخصية متاحة للاستهلاك الشخصي فقط.')

    def __str__(self):
        return f'{self.get_category_display()} — {self.order_item.product_name_ar_snapshot} × {self.quantity}'


class ExpenseCategory(TimeStampedModel):
    class CategoryType(models.TextChoices):
        INGREDIENTS='ingredients','مواد أولية'; DRINKS_SUPPLIES='drinks_supplies','مشروبات ومستلزمات'; PACKAGING='packaging','تغليف'; CLEANING='cleaning','تنظيف'; UTILITIES='utilities','كهرباء/مياه/خدمات'; RENT='rent','إيجار'; MAINTENANCE='maintenance','صيانة'; WAGES='wages','أجور'; TRANSPORT='transport','نقل'; EVENT_COST='event_cost','فعالية'; EQUIPMENT='equipment','معدات'; MARKETING='marketing','تسويق'; OTHER='other','أخرى'
    name_ar = models.CharField('تصنيف المصروف', max_length=120)
    name_en = models.CharField(max_length=120, blank=True)
    code = models.SlugField(max_length=80, unique=True)
    category_type = models.CharField(max_length=30, choices=CategoryType.choices, default=CategoryType.OTHER)
    is_active = models.BooleanField(default=True)
    sort_order = models.IntegerField(default=0)
    class Meta:
        ordering = ['sort_order','name_ar']
    def __str__(self):
        return _arabic_first(self, 'name_ar', 'name_en', fallback=self.code)

class Expense(TimeStampedModel):
    class PayeeType(models.TextChoices):
        VENDOR='vendor','مورد مسجل'; MANUAL='manual','مستفيد يدوي'
    class PostingState(models.TextChoices):
        DRAFT='draft','Draft'; POSTED='posted','Posted'; REVERSED='reversed','Reversed'; CANCELLED='cancelled','Cancelled'
    class PaymentMethod(models.TextChoices):
        CASH='cash','نقداً'; CARD='card','بطاقة'; BANK_TRANSFER='bank_transfer','حوالة بنكية'; MOBILE_TRANSFER='mobile_transfer','تحويل موبايل'; CREDIT='credit','آجل'; OTHER='other','أخرى'
    class PaidFrom(models.TextChoices):
        CASHBOX='cashbox','الصندوق'; OWNER='owner','المالك'; BANK='bank','البنك'; EXTERNAL='external','خارجي'; UNPAID='unpaid','غير مدفوع'
    class Status(models.TextChoices):
        DRAFT='draft','مسودة'; APPROVED='approved','معتمد'; PAID='paid','مدفوع'; CANCELLED='cancelled','ملغى'
    business_date = models.DateField('تاريخ العمل')
    category = models.ForeignKey(ExpenseCategory, on_delete=models.PROTECT, related_name='expenses', verbose_name='تصنيف المصروف')
    vendor = models.ForeignKey('vendors.Vendor', on_delete=models.SET_NULL, null=True, blank=True, related_name='expenses', verbose_name='البائع/المورد')
    payee_type = models.CharField(max_length=12, choices=PayeeType.choices, default=PayeeType.MANUAL)
    supplier_name = models.CharField('البائع/المورد', max_length=160, blank=True)
    title = models.CharField('مصروف', max_length=180)
    description = models.TextField(blank=True)
    amount_syp = models.PositiveIntegerField('المبلغ', validators=[MinValueValidator(1)])
    payment_method = models.CharField('طريقة الدفع', max_length=30, choices=PaymentMethod.choices, blank=True)
    paid_from = models.CharField('مدفوع من', max_length=20, choices=PaidFrom.choices, default=PaidFrom.UNPAID)
    financial_account = models.ForeignKey('FinancialAccount', on_delete=models.PROTECT, null=True, blank=True, related_name='paid_expenses')
    liability_account = models.ForeignKey('FinancialAccount', on_delete=models.PROTECT, null=True, blank=True, related_name='liability_expenses')
    posting_state = models.CharField(max_length=12, choices=PostingState.choices, default=PostingState.DRAFT)
    posting_version = models.PositiveIntegerField(default=0)
    approval_batch = models.ForeignKey('PostingBatch', on_delete=models.PROTECT, null=True, blank=True, related_name='approved_expenses')
    payment_batch = models.ForeignKey('PostingBatch', on_delete=models.PROTECT, null=True, blank=True, related_name='paid_expenses')
    reversal_batch = models.ForeignKey('PostingBatch', on_delete=models.PROTECT, null=True, blank=True, related_name='reversed_expenses')
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    receipt_media = models.ForeignKey('catalog.MediaAsset', on_delete=models.SET_NULL, null=True, blank=True, related_name='expense_receipts', verbose_name='إيصال')
    receipt_number = models.CharField('رقم الفاتورة', max_length=80, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='created_expenses')
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='approved_expenses')
    paid_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='paid_expenses')
    approved_at = models.DateTimeField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    cancellation_reason = models.TextField('سبب الإلغاء', blank=True)
    class Meta:
        ordering = ['-business_date','-created_at']
        permissions = [('add_expense_staff','Can add expense from staff finance')]
        constraints = [models.CheckConstraint(condition=Q(amount_syp__gt=0), name='expense_amount_positive', violation_error_message='مبلغ المصروف يجب أن يكون موجباً.')]
    def clean(self):
        if self.liability_account_id and self.liability_account.account_type != FinancialAccount.AccountType.LIABILITY:
            raise ValidationError({'liability_account':'يجب اختيار حساب التزام.'})
        if self.status == self.Status.PAID and not self.payment_method:
            raise ValidationError({'payment_method':'طريقة الدفع مطلوبة للمصروف المدفوع.'})
        if self.status == self.Status.CANCELLED and not (self.cancellation_reason or '').strip():
            raise ValidationError({'cancellation_reason':'سبب الإلغاء مطلوب.'})
    @property
    def supplier_label(self):
        return str(self.vendor) if self.vendor_id else (self.supplier_name or '—')
    def affects_cashbox(self):
        return (self.status == self.Status.PAID and self.payment_method == self.PaymentMethod.CASH and
                ((self.financial_account_id and self.financial_account.scope == 'cashbox') or
                 (not self.financial_account_id and self.paid_from == self.PaidFrom.CASHBOX)))
    def __str__(self):
        return f'{self.title} — {self.amount_syp} ل.س'

class CashMovement(TimeStampedModel):
    class MovementType(models.TextChoices):
        OPENING_CASH='opening_cash','رصيد افتتاحي'; OWNER_CASH_IN='owner_cash_in','إدخال نقد من المالك'; OWNER_CASH_OUT='owner_cash_out','سحب نقد من المالك'; CASH_EXPENSE='cash_expense','مصروف نقدي'; SUPPLIER_PAYMENT='supplier_payment','دفعة لمورد'; CASH_CORRECTION='cash_correction','تصحيح نقدي'; CASH_DEPOSIT='cash_deposit','إيداع'; CASH_WITHDRAWAL='cash_withdrawal','سحب'; REFUND='refund','استرجاع'; OTHER='other','أخرى'
    class Direction(models.TextChoices):
        IN='in','دخول'; OUT='out','خروج'
    business_date = models.DateField('تاريخ العمل')
    movement_type = models.CharField(max_length=30, choices=MovementType.choices)
    direction = models.CharField(max_length=5, choices=Direction.choices)
    amount_syp = models.DecimalField('المبلغ', max_digits=20, decimal_places=2, validators=[MinValueValidator(Decimal('0.01'))])
    related_expense = models.ForeignKey(Expense, on_delete=models.SET_NULL, null=True, blank=True, related_name='cash_movements')
    related_order = models.ForeignKey(Order, on_delete=models.SET_NULL, null=True, blank=True, related_name='cash_movements')
    related_payment = models.ForeignKey(Payment, on_delete=models.SET_NULL, null=True, blank=True, related_name='cash_movements')
    vendor = models.ForeignKey('vendors.Vendor', on_delete=models.SET_NULL, null=True, blank=True, related_name='cash_movements')
    title = models.CharField(max_length=180)
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='created_cash_movements')
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='approved_cash_movements')
    transfer = models.ForeignKey('Transfer', on_delete=models.PROTECT, null=True, blank=True, related_name='movement_projections')
    financial_account = models.ForeignKey('FinancialAccount', on_delete=models.PROTECT, null=True, blank=True, related_name='cash_movement_projections')
    transfer_leg = models.CharField(max_length=20, blank=True)
    is_cancelled = models.BooleanField(default=False)
    is_generated = models.BooleanField(default=False)
    cancellation_reason = models.TextField('سبب الإلغاء', blank=True)
    class Meta:
        ordering = ['-business_date','-created_at']
        permissions = [('add_cashmovement_staff','Can add cash movement from staff finance')]
        constraints = [
            models.CheckConstraint(condition=Q(amount_syp__gt=0), name='cash_movement_amount_positive', violation_error_message='مبلغ حركة الصندوق يجب أن يكون موجباً.'),
            models.CheckConstraint(condition=Q(direction__in=['in', 'out']), name='cash_movement_direction_valid', violation_error_message='اتجاه حركة الصندوق غير صالح.'),
            models.CheckConstraint(condition=Q(is_cancelled=False, cancellation_reason='') | Q(is_cancelled=True, cancellation_reason__gt=''), name='cash_movement_cancel_fields_consistent', violation_error_message='حقول إلغاء حركة الصندوق غير متناسقة.'),
            models.UniqueConstraint(fields=['related_expense'], condition=Q(related_expense__isnull=False, is_cancelled=False, is_generated=True), name='unique_active_generated_expense_cash_movement', violation_error_message='يوجد بالفعل قيد صندوق مولد نشط لهذا المصروف.'),
            models.UniqueConstraint(fields=['transfer', 'transfer_leg'], condition=Q(transfer__isnull=False), name='unique_transfer_movement_leg'),
        ]
    def clean(self):
        if self.transfer_id and (not self.is_generated or not self.financial_account_id or self.transfer_leg not in {'outgoing', 'incoming', 'reversal_outgoing', 'reversal_incoming'}):
            raise ValidationError('حركة التحويل يجب أن تكون إسقاطاً مولداً مرتبطاً بحساب وطرف تحويل صالح.')
        if self.movement_type == self.MovementType.CASH_CORRECTION and not (self.notes or '').strip():
            raise ValidationError({'notes':'سبب التصحيح مطلوب.'})
        if self.is_cancelled and not (self.cancellation_reason or '').strip():
            raise ValidationError({'cancellation_reason':'سبب الإلغاء مطلوب.'})
    def __str__(self):
        return f'{self.get_movement_type_display()} — {self.amount_syp} ل.س'

class InventoryItem(TimeStampedModel):
    class ItemType(models.TextChoices):
        INGREDIENT='ingredient','مكوّن'; DRINK_SUPPLY='drink_supply','مشروبات ومستلزمات'; PACKAGING='packaging','تغليف'; CLEANING='cleaning','تنظيف'; EQUIPMENT_CONSUMABLE='equipment_consumable','مستهلكات معدات'; OTHER='other','أخرى'
    class Unit(models.TextChoices):
        KG='kg','كغ'; G='g','غ'; LITER='liter','لتر'; ML='ml','مل'; PIECE='piece','قطعة'; PACK='pack','عبوة'; BOTTLE='bottle','زجاجة'; BOX='box','صندوق'; PORTION='portion','حصة'; OTHER='other','أخرى'
    name_ar = models.CharField('مادة مخزون', max_length=160)
    name_en = models.CharField(max_length=160, blank=True)
    code = models.CharField('SKU / Code', max_length=80, blank=True, unique=True, null=True)
    item_type = models.CharField('نوع المادة', max_length=30, choices=ItemType.choices, default=ItemType.INGREDIENT)
    unit = models.CharField('وحدة القياس', max_length=20, choices=Unit.choices, default=Unit.PIECE)
    current_quantity = models.DecimalField('الكمية الحالية', max_digits=12, decimal_places=3, default=0, validators=[MinValueValidator(0)])
    low_stock_threshold = models.DecimalField('حد التنبيه', max_digits=12, decimal_places=3, null=True, blank=True)
    estimated_unit_cost_syp = models.DecimalField('الكلفة التقديرية للوحدة', max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    preferred_vendor = models.ForeignKey('vendors.Vendor', on_delete=models.SET_NULL, null=True, blank=True, related_name='preferred_inventory_items', verbose_name='المورد المفضل')
    is_active = models.BooleanField('نشط', default=True)
    notes = models.TextField(blank=True)
    class Meta:
        ordering = ['name_ar']
        verbose_name = 'مادة مخزون'
        verbose_name_plural = 'مواد المخزون'
    def clean(self):
        if self.current_quantity is not None and self.current_quantity < 0: raise ValidationError({'current_quantity':'الكمية الحالية لا يمكن أن تكون سالبة.'})
        if self.code == '': self.code = None
    @property
    def is_low_stock(self):
        return self.low_stock_threshold is not None and self.current_quantity <= self.low_stock_threshold
    def __str__(self): return _arabic_first(self,'name_ar','name_en',fallback=self.code or str(self.pk))

class Purchase(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT='draft','مسودة'; RECEIVED='received','مستلمة'; PARTIALLY_PAID='partially_paid','مدفوعة جزئياً'; PAID='paid','مدفوعة'; CANCELLED='cancelled','ملغاة'
    class PaymentMethod(models.TextChoices):
        CASH='cash','نقداً'; CARD='card','بطاقة'; BANK_TRANSFER='bank_transfer','حوالة بنكية'; MOBILE_TRANSFER='mobile_transfer','تحويل موبايل'; CREDIT='credit','آجل'; OTHER='other','أخرى'
    class PaidFrom(models.TextChoices):
        CASHBOX='cashbox','الصندوق'; OWNER='owner','المالك'; BANK='bank','البنك'; EXTERNAL='external','خارجي'; UNPAID='unpaid','غير مدفوع'
    business_date = models.DateField('تاريخ العمل')
    vendor = models.ForeignKey('vendors.Vendor', on_delete=models.SET_NULL, null=True, blank=True, related_name='purchases', verbose_name='المورد')
    supplier_name = models.CharField('المورد', max_length=160, blank=True)
    invoice_number = models.CharField('رقم الفاتورة', max_length=80, blank=True)
    invoice_date = models.DateField('تاريخ الفاتورة', null=True, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    payment_method = models.CharField('طريقة الدفع', max_length=30, choices=PaymentMethod.choices, default=PaymentMethod.CREDIT)
    paid_from = models.CharField('مدفوع من', max_length=20, choices=PaidFrom.choices, default=PaidFrom.UNPAID)
    subtotal_syp = models.DecimalField(max_digits=14, decimal_places=2, default=0, validators=[MinValueValidator(0)])
    discount_syp = models.DecimalField(max_digits=14, decimal_places=2, default=0, validators=[MinValueValidator(0)])
    total_syp = models.DecimalField(max_digits=14, decimal_places=2, default=0, validators=[MinValueValidator(0)])
    related_expense = models.ForeignKey(Expense, on_delete=models.SET_NULL, null=True, blank=True, related_name='inventory_purchases')
    receipt_media = models.ForeignKey('catalog.MediaAsset', on_delete=models.SET_NULL, null=True, blank=True, related_name='purchase_receipts', verbose_name='إيصال')
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='created_purchases')
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='approved_purchases')
    received_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='received_purchases')
    received_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancellation_reason = models.TextField('سبب الإلغاء', blank=True)
    class Meta:
        ordering=['-business_date','-created_at']; verbose_name='عملية شراء'; verbose_name_plural='المشتريات'
        permissions = [('receive_purchase','Can receive purchase')]
    @property
    def amount_paid_syp(self):
        return self.payments.filter(reversed_at__isnull=True).aggregate(total=models.Sum('amount_syp'))['total'] or Decimal('0')
    @property
    def remaining_syp(self): return max(self.total_syp - self.amount_paid_syp, 0)
    @property
    def supplier_label(self): return str(self.vendor) if self.vendor_id else (self.supplier_name or '—')
    def recalculate_totals(self):
        self.subtotal_syp = sum((i.line_total_syp for i in self.items.all()), 0)
        self.total_syp = max(self.subtotal_syp - self.discount_syp, 0)
        return self.total_syp
    def clean(self):
        if self.discount_syp and self.subtotal_syp and self.discount_syp > self.subtotal_syp: raise ValidationError({'discount_syp':'الخصم لا يجوز أن يجعل مجموع الشراء سالباً.'})
        if self.status == self.Status.CANCELLED and not (self.cancellation_reason or '').strip(): raise ValidationError({'cancellation_reason':'سبب إلغاء الشراء مطلوب.'})
    def __str__(self): return f'{self.business_date} — {self.supplier_label} — {self.total_syp} ل.س'

class PurchaseItem(TimeStampedModel):
    purchase = models.ForeignKey(Purchase, on_delete=models.CASCADE, related_name='items')
    inventory_item = models.ForeignKey(InventoryItem, on_delete=models.PROTECT, related_name='purchase_items', verbose_name='مادة مخزون')
    quantity = models.DecimalField(max_digits=12, decimal_places=3, validators=[MinValueValidator(0.001)])
    unit = models.CharField('وحدة القياس', max_length=20, choices=InventoryItem.Unit.choices)
    unit_cost_syp = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(0)])
    line_total_syp = models.DecimalField(max_digits=14, decimal_places=2, default=0, validators=[MinValueValidator(0)])
    notes = models.TextField(blank=True)
    class Meta:
        verbose_name='بند شراء'; verbose_name_plural='بنود الشراء'
        constraints = [models.CheckConstraint(condition=Q(quantity__gt=0), name='purchase_item_quantity_positive', violation_error_message='كمية بند الشراء يجب أن تكون موجبة.')]
    def save(self,*args,**kwargs):
        self.line_total_syp = self.quantity * self.unit_cost_syp
        super().save(*args,**kwargs)
    def __str__(self): return f'{self.inventory_item} × {self.quantity}'


class OperationsImportReceipt(TimeStampedModel):
    """Stable identity for a purchase created by the operations workbook importer.

    Purchase has no external-reference/metadata field.  Keeping importer identity
    here avoids assigning business meaning to invoice numbers or free-form notes.
    """
    import_key = models.CharField(max_length=160, unique=True)
    kind = models.CharField(max_length=40, default='purchase')
    intent = models.JSONField(default=dict)
    purchase = models.OneToOneField(
        Purchase, on_delete=models.PROTECT, related_name='operations_import_receipt',
    )

    class Meta:
        ordering = ['-created_at']

class PurchaseReceipt(TimeStampedModel):
    purchase = models.ForeignKey(Purchase, on_delete=models.PROTECT, related_name='receipts')
    business_date = models.DateField()
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='purchase_receipts')
    idempotency_key = models.CharField(max_length=160, unique=True)
    reversed_at = models.DateTimeField(null=True, blank=True)
    reversed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='reversed_purchase_receipts')
    reversal_reason = models.TextField(blank=True)

class PurchaseReceiptLine(TimeStampedModel):
    receipt = models.ForeignKey(PurchaseReceipt, on_delete=models.PROTECT, related_name='lines')
    purchase_item = models.ForeignKey(PurchaseItem, on_delete=models.PROTECT, related_name='receipt_lines')
    received_quantity = models.DecimalField(max_digits=12, decimal_places=3, validators=[MinValueValidator(Decimal('0.001'))])
    class Meta:
        constraints = [models.UniqueConstraint(fields=['receipt', 'purchase_item'], name='unique_purchase_item_per_receipt')]

class PurchasePayment(TimeStampedModel):
    purchase = models.ForeignKey(Purchase, on_delete=models.PROTECT, related_name='payments')
    amount_syp = models.DecimalField(max_digits=14, decimal_places=2, validators=[MinValueValidator(Decimal('0.01'))])
    source_account = models.ForeignKey('FinancialAccount', on_delete=models.PROTECT, related_name='purchase_payments')
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='purchase_payments')
    approver = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='approved_purchase_payments')
    business_date = models.DateField()
    idempotency_key = models.CharField(max_length=160, unique=True)
    posting_batch = models.OneToOneField('PostingBatch', on_delete=models.PROTECT, related_name='purchase_payment')
    reversed_at = models.DateTimeField(null=True, blank=True)
    reversal_batch = models.OneToOneField('PostingBatch', on_delete=models.PROTECT, null=True, blank=True, related_name='reversed_purchase_payment')

class PurchaseReturn(TimeStampedModel):
    purchase = models.ForeignKey(Purchase, on_delete=models.PROTECT, related_name='returns')
    business_date = models.DateField()
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='purchase_returns')
    idempotency_key = models.CharField(max_length=160, unique=True)
    reason = models.TextField()
    reversed_at = models.DateTimeField(null=True, blank=True)

class PurchaseReturnLine(TimeStampedModel):
    purchase_return = models.ForeignKey(PurchaseReturn, on_delete=models.PROTECT, related_name='lines')
    receipt_line = models.ForeignKey(PurchaseReceiptLine, on_delete=models.PROTECT, null=True, blank=True, related_name='return_lines')
    purchase_item = models.ForeignKey(PurchaseItem, on_delete=models.PROTECT, related_name='return_lines')
    returned_quantity = models.DecimalField(max_digits=12, decimal_places=3, validators=[MinValueValidator(Decimal('0.001'))])

class StockMovement(TimeStampedModel):
    class MovementType(models.TextChoices):
        PURCHASE_RECEIVED='purchase_received','استلام شراء'; MANUAL_ADJUSTMENT='manual_adjustment','تعديل يدوي'; WASTE='waste','هدر'; INTERNAL_USE='internal_use','استخدام داخلي'; RETURN_TO_VENDOR='return_to_vendor','إرجاع للمورد'; CORRECTION='correction','تصحيح'; OPENING_BALANCE='opening_balance','رصيد افتتاحي'; SALE_DEDUCTION='sale_deduction','خصم بيع'; PRODUCTION_CONSUMPTION='production_consumption','استهلاك تحضير'; PRODUCTION_OUTPUT='production_output','إنتاج تحضير'; SALE_RETURN='sale_return','إرجاع خصم بيع'; OTHER='other','أخرى'
    class Direction(models.TextChoices): IN='in','إدخال'; OUT='out','إخراج'
    inventory_item = models.ForeignKey(InventoryItem, on_delete=models.PROTECT, related_name='stock_movements', verbose_name='مادة مخزون')
    business_date = models.DateField('تاريخ العمل')
    movement_type = models.CharField(max_length=30, choices=MovementType.choices)
    direction = models.CharField(max_length=5, choices=Direction.choices)
    quantity = models.DecimalField(max_digits=12, decimal_places=3, validators=[MinValueValidator(0.001)])
    unit = models.CharField('وحدة القياس', max_length=20, choices=InventoryItem.Unit.choices)
    unit_cost_syp = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    total_value_syp = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    related_purchase = models.ForeignKey(Purchase, on_delete=models.SET_NULL, null=True, blank=True, related_name='stock_movements')
    related_purchase_item = models.ForeignKey(PurchaseItem, on_delete=models.SET_NULL, null=True, blank=True, related_name='stock_movements')
    purchase_receipt_line = models.OneToOneField(PurchaseReceiptLine, on_delete=models.PROTECT, null=True, blank=True, related_name='stock_movement')
    purchase_return_line = models.OneToOneField(PurchaseReturnLine, on_delete=models.PROTECT, null=True, blank=True, related_name='stock_movement')
    related_expense = models.ForeignKey(Expense, on_delete=models.SET_NULL, null=True, blank=True, related_name='stock_movements')
    related_order = models.ForeignKey(Order, on_delete=models.SET_NULL, null=True, blank=True, related_name='stock_movements')
    related_order_item = models.ForeignKey('OrderItem', on_delete=models.SET_NULL, null=True, blank=True, related_name='stock_movements')
    product = models.ForeignKey(Product, on_delete=models.SET_NULL, null=True, blank=True, related_name='stock_movements')
    related_batch = models.ForeignKey('ProductionBatch', on_delete=models.SET_NULL, null=True, blank=True, related_name='stock_movements')
    reason = models.TextField('سبب الحركة', blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='created_stock_movements')
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='approved_stock_movements')
    is_cancelled = models.BooleanField(default=False)
    cancellation_reason = models.TextField('سبب الإلغاء', blank=True)
    class Meta:
        ordering=['-business_date','-created_at']; verbose_name='حركة مخزون'; verbose_name_plural='حركات المخزون'
        constraints = [
            models.CheckConstraint(condition=Q(quantity__gt=0), name='stock_movement_quantity_positive', violation_error_message='كمية حركة المخزون يجب أن تكون موجبة.'),
            models.CheckConstraint(condition=Q(direction__in=['in', 'out']), name='stock_movement_direction_valid', violation_error_message='اتجاه حركة المخزون غير صالح.'),
            models.CheckConstraint(condition=Q(is_cancelled=False, cancellation_reason='') | Q(is_cancelled=True, cancellation_reason__gt=''), name='stock_movement_cancel_fields_consistent', violation_error_message='حقول إلغاء حركة المخزون غير متناسقة.'),
        ]
    def clean(self):
        if self.movement_type in {self.MovementType.WASTE,self.MovementType.CORRECTION} and not (self.reason or '').strip(): raise ValidationError({'reason':'سبب الحركة مطلوب للهدر أو التصحيح.'})
        if self.direction == self.Direction.OUT and self.inventory_item_id and self.quantity and self.inventory_item.current_quantity < self.quantity and not self.is_cancelled: raise ValidationError({'quantity':'لا يمكن إخراج كمية أكبر من المخزون الحالي.'})
    def apply_to_stock(self):
        if self.is_cancelled: return
        item=self.inventory_item
        item.current_quantity = item.current_quantity + self.quantity if self.direction == self.Direction.IN else item.current_quantity - self.quantity
        item.full_clean(); item.save(update_fields=['current_quantity','updated_at'])
    def __str__(self): return f'{self.get_movement_type_display()} — {self.inventory_item} — {self.quantity}'

class ProductRecipeItem(TimeStampedModel):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='recipe_items', verbose_name='وصفة المنتج')
    inventory_item = models.ForeignKey(InventoryItem, on_delete=models.PROTECT, related_name='recipe_items', verbose_name='مادة مستخدمة')
    quantity_per_unit = models.DecimalField('الكمية لكل وحدة', max_digits=12, decimal_places=3, validators=[MinValueValidator(0.001)])
    unit = models.CharField('وحدة القياس', max_length=20, choices=InventoryItem.Unit.choices)
    waste_factor_percent = models.DecimalField('نسبة الهدر', max_digits=6, decimal_places=2, default=0, validators=[MinValueValidator(0)])
    is_active = models.BooleanField('نشط', default=True)
    notes = models.TextField('ملاحظات الوصفة', blank=True)
    class Meta: verbose_name='وصفة المنتج'; verbose_name_plural='وصفات المنتجات'; unique_together=(('product','inventory_item','unit'),)
    def clean(self):
        if self.quantity_per_unit is not None and self.quantity_per_unit <= 0: raise ValidationError({'quantity_per_unit':'الكمية لكل وحدة يجب أن تكون أكبر من صفر.'})
        if self.waste_factor_percent is not None and self.waste_factor_percent < 0: raise ValidationError({'waste_factor_percent':'نسبة الهدر يجب ألا تكون سالبة.'})
    def line_cost(self):
        if self.inventory_item.estimated_unit_cost_syp is None: return None
        base = self.quantity_per_unit * self.inventory_item.estimated_unit_cost_syp
        return base * (Decimal('1') + (self.waste_factor_percent or 0) / Decimal('100'))
    def __str__(self): return f'{self.product} — {self.inventory_item}'


class ProductionBatch(TimeStampedModel):
    class BatchType(models.TextChoices):
        PREPARED_FOOD='prepared_food','طعام محضر'; DRINK_BASE='drink_base','أساس مشروب'; SAUCE='sauce','صلصة'; MIX='mix','خلطة'; PREP_COMPONENT='prep_component','مكوّن تحضير'; OTHER='other','أخرى'
    class Unit(models.TextChoices):
        PORTION='portion','حصة'; PIECE='piece','قطعة'; TRAY='tray','صينية'; LITER='liter','لتر'; ML='ml','مل'; KG='kg','كغ'; G='g','غ'; OTHER='other','أخرى'
    class Status(models.TextChoices):
        PLANNED='planned','مخططة'; IN_PROGRESS='in_progress','قيد التحضير'; COMPLETED='completed','مكتملة'; CANCELLED='cancelled','ألغيت'
    product = models.ForeignKey(Product, on_delete=models.SET_NULL, null=True, blank=True, related_name='production_batches', verbose_name='المنتج')
    batch_name_ar = models.CharField('دفعة تحضير', max_length=180)
    batch_name_en = models.CharField(max_length=180, blank=True)
    business_date = models.DateField('تاريخ العمل')
    batch_type = models.CharField(max_length=30, choices=BatchType.choices, default=BatchType.PREPARED_FOOD)
    planned_quantity = models.DecimalField('الكمية المخططة', max_digits=12, decimal_places=3, default=0, validators=[MinValueValidator(0)])
    produced_quantity = models.DecimalField('الكمية المنتجة', max_digits=12, decimal_places=3, default=0, validators=[MinValueValidator(0)])
    unit = models.CharField('الوحدة', max_length=20, choices=Unit.choices, default=Unit.PORTION)
    estimated_unit_cost_syp = models.DecimalField('الكلفة التقديرية للوحدة', max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    total_estimated_cost_syp = models.DecimalField('الكلفة التقديرية الكلية', max_digits=14, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PLANNED)
    prepared_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='prepared_batches')
    completed_at = models.DateTimeField(null=True, blank=True)
    cancellation_reason = models.TextField('سبب الإلغاء', blank=True)
    output_inventory_item = models.ForeignKey(InventoryItem, on_delete=models.SET_NULL, null=True, blank=True, related_name='output_batches', verbose_name='مادة مخزون ناتجة')
    output_quantity = models.DecimalField('كمية الناتج', max_digits=12, decimal_places=3, default=0, validators=[MinValueValidator(0)])
    output_unit = models.CharField('وحدة الناتج', max_length=20, choices=InventoryItem.Unit.choices, blank=True)
    notes = models.TextField(blank=True)
    class Meta: ordering=['-business_date','-created_at']; verbose_name='دفعة تحضير'; verbose_name_plural='دفعات التحضير'
    def clean(self):
        if self.status == self.Status.CANCELLED and not (self.cancellation_reason or '').strip(): raise ValidationError({'cancellation_reason':'سبب الإلغاء مطلوب.'})
    def __str__(self): return self.batch_name_ar or self.batch_name_en or f'Batch {self.pk}'

class ProductionBatchIngredient(TimeStampedModel):
    batch = models.ForeignKey(ProductionBatch, on_delete=models.CASCADE, related_name='ingredients')
    inventory_item = models.ForeignKey(InventoryItem, on_delete=models.PROTECT, related_name='batch_ingredients', verbose_name='مكوّن')
    planned_quantity = models.DecimalField('الكمية المخططة', max_digits=12, decimal_places=3, default=0, validators=[MinValueValidator(0)])
    actual_quantity = models.DecimalField('الكمية الفعلية', max_digits=12, decimal_places=3, default=0, validators=[MinValueValidator(0)])
    unit = models.CharField('وحدة القياس', max_length=20, choices=InventoryItem.Unit.choices)
    estimated_unit_cost_syp_snapshot = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    estimated_line_cost_syp_snapshot = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    notes = models.TextField(blank=True)
    class Meta: verbose_name='مكوّن دفعة تحضير'; verbose_name_plural='مكوّنات دفعات التحضير'
    def save(self,*args,**kwargs):
        if self.inventory_item_id and self.estimated_unit_cost_syp_snapshot is None: self.estimated_unit_cost_syp_snapshot = self.inventory_item.estimated_unit_cost_syp
        if self.estimated_unit_cost_syp_snapshot is not None: self.estimated_line_cost_syp_snapshot = self.actual_quantity * self.estimated_unit_cost_syp_snapshot
        super().save(*args,**kwargs)
    def __str__(self): return f'{self.batch} — {self.inventory_item}'


class DailyClose(TimeStampedModel):
    class Status(models.TextChoices):
        OPEN='open','مفتوح'; CLOSED='closed','مغلق'; REOPENED='reopened','أعيد فتحه'
    account = models.ForeignKey('FinancialAccount', on_delete=models.PROTECT, null=True, blank=True,
                                related_name='period_closes', verbose_name='الحساب المالي')
    business_date = models.DateField(verbose_name='تاريخ العمل')
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.CLOSED)
    opening_cash_syp = models.IntegerField(default=0, verbose_name='النقد الافتتاحي')
    cash_sales_syp = models.PositiveIntegerField(default=0, verbose_name='مبيعات نقدية')
    non_cash_sales_syp = models.PositiveIntegerField(default=0, verbose_name='مبيعات غير نقدية')
    total_payments_syp = models.PositiveIntegerField(default=0, verbose_name='إجمالي الدفعات')
    unpaid_orders_syp = models.PositiveIntegerField(default=0, verbose_name='غير مدفوع')
    partial_payments_syp = models.PositiveIntegerField(default=0, verbose_name='مدفوع جزئياً')
    discounts_syp = models.PositiveIntegerField(default=0, verbose_name='الخصومات')
    cancelled_orders_syp = models.PositiveIntegerField(default=0, verbose_name='قيمة الطلبات الملغاة')
    refunds_or_reversals_syp = models.PositiveIntegerField(default=0, verbose_name='المسترد/المعكوس')
    expected_cash_syp = models.IntegerField(default=0, verbose_name='النقد المتوقع')
    actual_cash_counted_syp = models.PositiveIntegerField(default=0, verbose_name='النقد الفعلي')
    cash_difference_syp = models.IntegerField(default=0, verbose_name='الفرق')
    notes = models.TextField(blank=True)
    closed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='daily_closes')
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='approved_daily_closes')
    closed_at = models.DateTimeField(null=True, blank=True)
    is_finalized = models.BooleanField(default=True)
    reopened_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='reopened_daily_closes')
    reopened_at = models.DateTimeField(null=True, blank=True)
    reopen_reason = models.TextField(blank=True)
    close_snapshot = models.JSONField(default=dict, blank=True, editable=False)

    class Meta:
        permissions = [('view_finance_dashboard','Can view finance dashboard'), ('close_business_day','Can close business day'), ('reopen_business_day','Can reopen business day')]
        constraints = [models.UniqueConstraint(fields=['account', 'business_date'], condition=Q(is_finalized=True), name='unique_active_close_per_account_date')]

    def __str__(self):
        return f'إغلاق اليوم {self.business_date}'


class DailyCloseRevision(TimeStampedModel):
    daily_close = models.ForeignKey(DailyClose, on_delete=models.CASCADE, related_name='revisions')
    revision_type = models.CharField(max_length=30)
    snapshot = models.JSONField(default=dict, blank=True)
    reason = models.TextField(blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='daily_close_revisions')

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.daily_close.business_date} — {self.revision_type}'

    def save(self, *args, **kwargs):
        if self.pk and type(self).objects.filter(pk=self.pk).exists():
            raise ValidationError('Daily-close snapshots are immutable; append a revision instead.')
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError('Daily-close snapshots are immutable and cannot be deleted.')


class PostingCommand(TimeStampedModel):
    """Durable idempotency receipt for a financially meaningful command."""
    key = models.CharField(max_length=160, unique=True)
    command = models.CharField(max_length=80)
    source_type = models.CharField(max_length=80, blank=True)
    source_id = models.CharField(max_length=80, blank=True)
    result_type = models.CharField(max_length=80, blank=True)
    result_id = models.CharField(max_length=80, blank=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    channel = models.CharField(max_length=40, blank=True)
    request_metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ['-created_at']


class PostingReconciliationFailure(TimeStampedModel):
    """Records a discovered write which bypassed the posting service."""
    record_type = models.CharField(max_length=80)
    record_id = models.CharField(max_length=80)
    reason = models.TextField()
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['record_type', 'record_id'], name='unique_posting_bypass_failure')]


class FinanceReconciliationState(TimeStampedModel):
    """Durable cursor for an explicitly requested reconciliation backfill."""
    operation = models.CharField(max_length=80)
    record_type = models.CharField(max_length=80)
    record_id = models.CharField(max_length=80)
    status = models.CharField(max_length=20, default='completed')
    details = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=['operation', 'record_type', 'record_id'], name='unique_finance_reconciliation_step')]


class FinanceReviewItem(TimeStampedModel):
    """Persistent human review queue; reconciliation never guesses identities."""
    issue_code = models.CharField(max_length=80)
    record_type = models.CharField(max_length=80)
    record_id = models.CharField(max_length=80)
    reason = models.TextField()
    details = models.JSONField(default=dict, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=['issue_code', 'record_type', 'record_id'], name='unique_open_finance_review_item')]


class FinancialAccount(TimeStampedModel):
    """Stable-code ledger account; display names are deliberately not identifiers."""

    class AccountType(models.TextChoices):
        ASSET = 'asset', 'Asset'
        LIABILITY = 'liability', 'Liability'
        EQUITY = 'equity', 'Equity'
        REVENUE = 'revenue', 'Revenue'
        EXPENSE = 'expense', 'Expense'
        CLEARING = 'clearing', 'Clearing'

    class NegativeBalancePolicy(models.TextChoices):
        ALLOW = 'allow', 'Allow'
        WARN = 'warn', 'Warn'
        FORBID = 'forbid', 'Forbid'

    code = models.CharField(max_length=80, unique=True)
    name_ar = models.CharField(max_length=160)
    name_en = models.CharField(max_length=160, blank=True)
    account_type = models.CharField(max_length=20, choices=AccountType.choices)
    scope = models.CharField(max_length=80, blank=True)
    business_unit = models.CharField(max_length=80, blank=True)
    is_active = models.BooleanField(default=False)
    currency = models.CharField(max_length=3, default='SYP')
    negative_balance_policy = models.CharField(
        max_length=10, choices=NegativeBalancePolicy.choices, default=NegativeBalancePolicy.FORBID
    )

    class Meta:
        ordering = ['code']

    def __str__(self):
        code = self.code or str(self.pk or '')
        name = self.name_ar or self.name_en or 'حساب مالي'
        return f'{code} — {name}' if code else str(name)


class PostingBatch(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = 'draft', 'Draft'
        PENDING = 'pending', 'Pending approval'
        POSTED = 'posted', 'Posted'
        REVERSED = 'reversed', 'Reversed'
        CANCELLED = 'cancelled', 'Cancelled'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    operation_type = models.CharField(max_length=80)
    source_content_type = models.ForeignKey(ContentType, on_delete=models.PROTECT, null=True, blank=True)
    source_object_id = models.CharField(max_length=80, null=True, blank=True)
    source = GenericForeignKey('source_content_type', 'source_object_id')
    business_date = models.DateField()
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.DRAFT)
    idempotency_key = models.CharField(max_length=160, unique=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='posting_batches')
    approver = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='approved_posting_batches')
    posted_at = models.DateTimeField(null=True, blank=True)
    reversed_at = models.DateTimeField(null=True, blank=True)
    reversal_of = models.ForeignKey('self', on_delete=models.PROTECT, null=True, blank=True, related_name='reversals')
    reason = models.TextField(blank=True)
    channel = models.CharField(max_length=40, blank=True)
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.CheckConstraint(
                condition=(Q(source_content_type__isnull=True, source_object_id__isnull=True) |
                           Q(source_content_type__isnull=False, source_object_id__isnull=False)),
                name='posting_source_complete_or_empty',
            ),
            models.CheckConstraint(
                condition=(Q(status='posted', posted_at__isnull=False, reversed_at__isnull=True) |
                           Q(status='reversed', posted_at__isnull=False, reversed_at__isnull=False) |
                           Q(status__in=['draft', 'pending', 'cancelled'], posted_at__isnull=True, reversed_at__isnull=True)),
                name='posting_batch_valid_state_times',
            ),
            models.CheckConstraint(
                condition=Q(reversal_of__isnull=True) | Q(status='posted'),
                name='posting_reversal_is_posted',
            ),
            models.UniqueConstraint(
                fields=['source_content_type', 'source_object_id', 'operation_type'],
                condition=Q(status__in=['pending', 'posted']),
                name='unique_active_posting_per_source',
            ),
            models.UniqueConstraint(fields=['reversal_of'], condition=Q(reversal_of__isnull=False), name='unique_reversal_per_posting_batch', violation_error_message='تم إنشاء عكس لهذا القيد مسبقاً.'),
        ]

    def is_balanced(self):
        totals = self.entries.aggregate(debits=models.Sum('debit'), credits=models.Sum('credit'))
        return (totals['debits'] or Decimal('0')) == (totals['credits'] or Decimal('0'))

    def clean(self):
        super().clean()
        if self.status in {self.Status.POSTED, self.Status.REVERSED} and self.pk and not self.is_balanced():
            raise ValidationError({'status': 'يجب أن يتساوى مجموع المدين والدائن قبل ترحيل القيد.'})


class PostingEntry(TimeStampedModel):
    class EntryRole(models.TextChoices):
        PRINCIPAL = 'principal', 'Principal'
        TAX = 'tax', 'Tax'
        FEE = 'fee', 'Fee'
        DISCOUNT = 'discount', 'Discount'
        ROUNDING = 'rounding', 'Rounding'
        CLEARING = 'clearing', 'Clearing'
        OTHER = 'other', 'Other'

    batch = models.ForeignKey(PostingBatch, on_delete=models.PROTECT, related_name='entries')
    account = models.ForeignKey(FinancialAccount, on_delete=models.PROTECT, related_name='entries')
    debit = models.DecimalField(max_digits=20, decimal_places=2, null=True, blank=True)
    credit = models.DecimalField(max_digits=20, decimal_places=2, null=True, blank=True)
    entry_role = models.CharField(max_length=20, choices=EntryRole.choices, default=EntryRole.PRINCIPAL)
    description = models.CharField(max_length=240, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(Q(debit__gt=0, credit__isnull=True) | Q(credit__gt=0, debit__isnull=True)),
                name='posting_entry_one_positive_side',
            ),
        ]

    @property
    def signed_amount(self):
        return (self.debit or Decimal('0')) - (self.credit or Decimal('0'))


class Transfer(TimeStampedModel):
    class State(models.TextChoices):
        DRAFT = 'draft', 'Draft'
        POSTED = 'posted', 'Posted'
        REVERSED = 'reversed', 'Reversed'
        CANCELLED = 'cancelled', 'Cancelled'

    source_account = models.ForeignKey(FinancialAccount, on_delete=models.PROTECT, related_name='outgoing_transfers')
    destination_account = models.ForeignKey(FinancialAccount, on_delete=models.PROTECT, related_name='incoming_transfers')
    amount = models.DecimalField(max_digits=20, decimal_places=2)
    state = models.CharField(max_length=12, choices=State.choices, default=State.DRAFT)
    business_date = models.DateField()
    reason = models.TextField(blank=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='created_transfers')
    approver = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='approved_transfers')
    posting_batch = models.OneToOneField(PostingBatch, on_delete=models.PROTECT, null=True, blank=True, related_name='transfer')
    reversal_batch = models.OneToOneField(PostingBatch, on_delete=models.PROTECT, null=True, blank=True, related_name='reversed_transfer')

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name='transfer_amount_positive'),
            models.CheckConstraint(condition=~Q(source_account=models.F('destination_account')), name='transfer_accounts_distinct'),
            models.CheckConstraint(
                condition=(Q(state__in=['posted', 'reversed'], posting_batch__isnull=False) |
                           Q(state__in=['draft', 'cancelled'], posting_batch__isnull=True)),
                name='transfer_valid_state_batch',
            ),
        ]

    def clean(self):
        super().clean()
        if self.source_account_id and not self.source_account.is_active:
            raise ValidationError({'source_account': 'يجب أن يكون حساب المصدر فعالاً.'})
        if self.destination_account_id and not self.destination_account.is_active:
            raise ValidationError({'destination_account': 'يجب أن يكون حساب الوجهة فعالاً.'})
        if not (self.reason or '').strip():
            raise ValidationError({'reason': 'سبب التحويل مطلوب.'})


class AuditEvent(models.Model):
    """Append-only audit record for financial and operational corrections."""
    created_at = models.DateTimeField(auto_now_add=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='audit_events')
    approver = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='approved_audit_events')
    action = models.CharField(max_length=120)
    source_content_type = models.ForeignKey(ContentType, on_delete=models.PROTECT, null=True, blank=True)
    source_object_id = models.CharField(max_length=80, blank=True)
    source = GenericForeignKey('source_content_type', 'source_object_id')
    before_snapshot = models.JSONField(default=dict, blank=True)
    after_snapshot = models.JSONField(default=dict, blank=True)
    request_key = models.CharField(max_length=160, blank=True, db_index=True)
    channel = models.CharField(max_length=40, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True)
    reversal_of = models.ForeignKey('self', on_delete=models.PROTECT, null=True, blank=True, related_name='reversal_events')
    correction_of = models.ForeignKey('self', on_delete=models.PROTECT, null=True, blank=True, related_name='correction_events')

    class Meta:
        constraints = [models.UniqueConstraint(fields=['reversal_of'], condition=Q(reversal_of__isnull=False), name='unique_reversal_per_audit_event', violation_error_message='تم تسجيل عكس لهذا الحدث مسبقاً.')]

    def save(self, *args, **kwargs):
        if self.pk and type(self).objects.filter(pk=self.pk).exists():
            raise ValidationError('Audit events are immutable; append a correction or reversal instead.')
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError('Audit events are immutable and cannot be deleted.')


class InventoryConsumptionRequest(TimeStampedModel):
    """Direct consumption with linked stock-only issue/return; never a ledger entry."""

    class Category(models.TextChoices):
        HUB_HOSPITALITY = 'hub_hospitality', 'ضيافة هَب'
        OWNER_PERSONAL = 'owner_personal', 'استخدام شخصي للمالك'
        STAFF = 'staff', 'استهلاك الموظفين'
        EVENT = 'event', 'ضيافة فعالية أو ترويج'

    class State(models.TextChoices):
        PENDING = 'pending_policy', 'بانتظار التأكيد'
        REVIEWED = 'reviewed', 'بانتظار تأكيد الصرف (مراجع سابقاً)'
        ISSUED = 'issued', 'تم الخصم'
        REVERSED = 'reversed', 'تمت إعادة الكمية'
        CANCELLED = 'cancelled', 'ملغى دون أثر على المخزون'

    inventory_item = models.ForeignKey('InventoryItem', on_delete=models.PROTECT, related_name='consumption_requests')
    category = models.CharField(max_length=24, choices=Category.choices)
    state = models.CharField(max_length=20, choices=State.choices, default=State.PENDING)
    business_date = models.DateField()
    entered_quantity = models.DecimalField(max_digits=15, decimal_places=6)
    entered_unit = models.CharField(max_length=20, choices=InventoryItem.Unit.choices)
    base_quantity = models.DecimalField(max_digits=12, decimal_places=3)
    base_unit = models.CharField(max_length=20, choices=InventoryItem.Unit.choices)
    stock_quantity_at_request = models.DecimalField(max_digits=12, decimal_places=3)
    unit_cost_estimate_syp = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    total_cost_estimate_syp = models.DecimalField(max_digits=16, decimal_places=2, null=True, blank=True)
    reason = models.CharField(max_length=255)
    beneficiary_note = models.CharField(max_length=120, blank=True)
    event_label = models.CharField(max_length=120, blank=True)
    owner_treatment = models.CharField(max_length=24, choices=OrderConsumption.OwnerTreatment.choices, blank=True)
    request_key = models.UUIDField(unique=True)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='inventory_consumption_requests')
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='reviewed_inventory_consumption_requests')
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.CharField(max_length=255, blank=True)
    cancelled_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='cancelled_inventory_consumption_requests')
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancellation_reason = models.CharField(max_length=255, blank=True)

    issue_movement = models.OneToOneField('StockMovement', null=True, blank=True, on_delete=models.PROTECT, related_name='internal_consumption_issue')
    reversal_movement = models.OneToOneField('StockMovement', null=True, blank=True, on_delete=models.PROTECT, related_name='internal_consumption_reversal')
    reversal_kind = models.CharField(max_length=20, blank=True, choices=[('physical_return', 'إرجاع فعلي'), ('entry_error', 'تصحيح خصم خاطئ')])

    class Meta:
        ordering = ['-business_date', '-created_at']
        constraints = [
            models.CheckConstraint(condition=(Q(state__in=['pending_policy', 'reviewed', 'cancelled'], issue_movement__isnull=True, reversal_movement__isnull=True, reversal_kind='') | Q(state='issued', issue_movement__isnull=False, reversal_movement__isnull=True, reversal_kind='') | Q(state='reversed', issue_movement__isnull=False, reversal_movement__isnull=False, reversal_kind__in=['physical_return', 'entry_error'])), name='consumption_stock_state_consistent'),
            models.CheckConstraint(condition=Q(base_quantity__gt=0), name='internal_use_request_quantity_positive'),
            models.CheckConstraint(condition=Q(entered_quantity__gt=0), name='internal_use_request_entered_positive'),
        ]

    def clean(self):
        super().clean()
        if self.category != self.Category.OWNER_PERSONAL and self.owner_treatment:
            raise ValidationError('نوع التسوية الشخصية متاح للمالك فقط.')
        if self.category == self.Category.EVENT and not self.event_label:
            raise ValidationError('أدخل اسم الفعالية لهذا الطلب.')
        if self.category != self.Category.EVENT and self.event_label:
            raise ValidationError('اسم الفعالية مسموح لطلبات الفعاليات فقط.')
        if self.state == self.State.REVIEWED and (not self.reviewed_at or not self.review_note):
            raise ValidationError('المراجعة تتطلب وقتاً وملاحظة.')
        if self.state == self.State.CANCELLED and (not self.cancelled_at or not self.cancellation_reason):
            raise ValidationError('إلغاء الطلب يتطلب وقت الإلغاء وسببه.')

    def __str__(self):
        return f'{self.get_category_display()} · {self.inventory_item} · {self.base_quantity} {self.base_unit}'


class LocalExchangeRatePolicy(TimeStampedModel):
    """One editable Sweida adjustment, separate from public market observations."""

    sweida_offset_syp = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)

    def clean(self):
        super().clean()
        if self.pk != 1 or not (-Decimal('50') <= self.sweida_offset_syp <= Decimal('50')):
            raise ValidationError('فرق سعر السويداء يجب أن يكون بين -50 و+50 ليرة جديدة.')

    def __str__(self):
        return f'فرق السويداء: {self.sweida_offset_syp} ل.س لكل دولار'


class ImportedMarketRate(TimeStampedModel):
    """Data-only market rate pending manual, superuser-authorized approval."""

    class Status(models.TextChoices):
        PENDING = 'pending', 'بانتظار المراجعة'
        APPROVED = 'approved', 'معتمد'
        REJECTED = 'rejected', 'مرفوض'

    source_fingerprint = models.CharField(max_length=64, unique=True)
    raw_sha256 = models.CharField(max_length=64)
    source_timestamp = models.DateTimeField()
    reference_buy_syp = models.DecimalField(max_digits=12, decimal_places=2)
    reference_sell_syp = models.DecimalField(max_digits=12, decimal_places=2)
    business_date = models.DateField()
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    applied_offset_syp = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    approved_exchange_rate = models.OneToOneField('ExchangeRate', on_delete=models.PROTECT, null=True, blank=True)
    review_note = models.CharField(max_length=500, blank=True)

    class Meta:
        ordering = ['-source_timestamp', '-created_at']

    def __str__(self):
        return f'{self.business_date}: {self.reference_buy_syp} / {self.reference_sell_syp} — {self.get_status_display()}'


class ExchangeRate(TimeStampedModel):
    """Append-only published rate, expressed as new SYP for one foreign unit."""
    base_currency = models.CharField(max_length=8, default='SYP_NEW', editable=False)
    foreign_currency = models.CharField(max_length=8, default='USD')
    rate_to_base = models.DecimalField(max_digits=20, decimal_places=8)
    effective_date = models.DateField(db_index=True)
    source = models.CharField(max_length=200, blank=True)
    note = models.TextField(blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                   related_name='created_exchange_rates')
    superseded_by = models.OneToOneField('self', on_delete=models.PROTECT, null=True, blank=True,
                                        related_name='supersedes')

    class Meta:
        ordering = ['-effective_date', '-created_at']
        permissions = [
            ('view_exchange_rates', 'Can view exchange rates'),
            ('create_today_exchange_rate', "Can create today's exchange rate"),
            ('correct_exchange_rate', 'Can supersede an exchange rate'),
            ('use_stale_exchange_rate', 'Can use a stale exchange rate'),
            ('approve_high_risk_amount', 'Can approve high-risk amounts'),
            ('perform_currency_conversion', 'Can perform currency conversions'),
            ('view_usd_balances', 'Can view USD balances'),
        ]
        constraints = [models.CheckConstraint(condition=Q(rate_to_base__gte=1), name='exchange_rate_not_reciprocal')]

    def clean(self):
        if self.base_currency != 'SYP_NEW' or self.foreign_currency != 'USD':
            raise ValidationError('الاتجاه المدعوم هو: 1 USD = ___ ل.س جديدة.')
        if self.rate_to_base is None or self.rate_to_base < 1:
            raise ValidationError({'rate_to_base': 'أدخل عدد الليرات الجديدة لكل دولار؛ السعر الصفري أو المقلوب غير مقبول.'})
        if self.pk and type(self).objects.filter(pk=self.pk).exists():
            old = type(self).objects.get(pk=self.pk)
            immutable = ('rate_to_base', 'effective_date', 'source', 'note', 'foreign_currency')
            if any(getattr(old, f) != getattr(self, f) for f in immutable):
                raise ValidationError('سجل السعر تاريخي وغير قابل للتعديل؛ أنشئ تصحيحاً يسجّل كسجل جديد.')

    def __str__(self):
        return f'1 USD = {self.rate_to_base.normalize()} ل.س جديدة ({self.effective_date})'


class CurrencyEntrySnapshot(TimeStampedModel):
    """Immutable currency facts attached to any source transaction without another posting."""
    source_content_type = models.ForeignKey(ContentType, on_delete=models.PROTECT)
    source_object_id = models.CharField(max_length=80)
    source = GenericForeignKey('source_content_type', 'source_object_id')
    operation = models.CharField(max_length=60)
    field_name = models.CharField(max_length=80)
    transaction_currency = models.CharField(max_length=8, default='SYP_NEW')
    settlement_currency = models.CharField(max_length=8, default='SYP_NEW')
    original_amount = models.DecimalField(max_digits=20, decimal_places=2)
    exchange_rate_to_base = models.DecimalField(max_digits=20, decimal_places=8, default=1)
    base_amount_syp = models.DecimalField(max_digits=20, decimal_places=2)
    exchange_rate_record = models.ForeignKey(ExchangeRate, on_delete=models.PROTECT, null=True, blank=True)
    rate_effective_date = models.DateField(null=True, blank=True)
    rate_source_snapshot = models.CharField(max_length=200, blank=True)
    rate_selected_automatically = models.BooleanField(default=True)
    confirmed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                     related_name='confirmed_currency_entries')
    risk_level = models.CharField(max_length=32, default='normal')
    risk_reason_codes = models.JSONField(default=list, blank=True)
    suggested_amount = models.DecimalField(max_digits=20, decimal_places=2, null=True, blank=True)
    equivalent_old_syp = models.DecimalField(max_digits=22, decimal_places=2, null=True, blank=True)
    thresholds_applied = models.JSONField(default=dict, blank=True)
    acknowledged = models.BooleanField(default=False)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                    related_name='approved_currency_entries')

    class Meta:
        constraints = [models.UniqueConstraint(fields=['source_content_type', 'source_object_id', 'operation', 'field_name'],
                                                name='one_currency_snapshot_per_source_field')]

    def save(self, *args, **kwargs):
        if self.pk and type(self).objects.filter(pk=self.pk).exists():
            raise ValidationError('لقطة العملة غير قابلة للتعديل.')
        return super().save(*args, **kwargs)


class Member(TimeStampedModel, PublicCodeModel):
    name_ar = models.CharField(max_length=120)
    name_en = models.CharField(max_length=120, blank=True)
    phone = models.CharField(max_length=30, unique=True)
    balance_syp = models.IntegerField(default=0)
    default_plan = models.ForeignKey('members.MembershipPlan', on_delete=models.SET_NULL, null=True, blank=True)

    def __str__(self):
        name = _arabic_first(self, 'name_ar', 'name_en', fallback=self.phone)
        return f'{name} — {self.phone}' if self.phone else name


class InternetPackage(TimeStampedModel, PublicCodeModel):
    class AccessMode(models.TextChoices):
        TIMED_SESSION = 'timed_session', 'جلسة محددة الوقت'
        VALIDITY_PASS = 'validity_pass', 'بطاقة صلاحية'
        ALLOWANCE = 'allowance', 'رصيد دقائق'
        UNLIMITED = 'unlimited', 'غير محدود'
        MEMBERSHIP_CREDIT = 'membership_credit', 'رصيد العضوية'

    class ActivationPolicy(models.TextChoices):
        ON_PURCHASE = 'on_purchase', 'عند الشراء'
        ON_FIRST_USE = 'on_first_use', 'عند أول استخدام'
        MANUAL = 'manual', 'يدوي'

    class ValidityUnit(models.TextChoices):
        MINUTES = 'minutes', 'دقيقة'
        DAYS = 'days', 'يوم'
        WEEKS = 'weeks', 'أسبوع'
        MONTHS = 'months', 'شهر'

    name_ar = models.CharField(max_length=120)
    name_en = models.CharField(max_length=120, blank=True)
    description_ar = models.TextField(blank=True)
    description_en = models.TextField(blank=True)
    duration_minutes = models.PositiveIntegerField(default=0)
    price_syp = models.PositiveIntegerField()
    code = models.SlugField(max_length=50, unique=True, null=True, blank=True)
    is_active = models.BooleanField(default=True)
    sort_order = models.IntegerField(default=0)
    access_mode = models.CharField(max_length=24, choices=AccessMode.choices, default=AccessMode.TIMED_SESSION)
    activation_policy = models.CharField(max_length=24, choices=ActivationPolicy.choices, default=ActivationPolicy.ON_PURCHASE)
    validity_value = models.PositiveIntegerField(null=True, blank=True)
    validity_unit = models.CharField(max_length=12, choices=ValidityUnit.choices, blank=True)
    session_minutes_limit = models.PositiveIntegerField(null=True, blank=True)
    total_minutes_limit = models.PositiveIntegerField(null=True, blank=True)
    daily_minutes_limit = models.PositiveIntegerField(null=True, blank=True)
    bandwidth_profile = models.ForeignKey('InternetBandwidthProfile', on_delete=models.PROTECT, null=True, blank=True, related_name='packages')
    max_concurrent_devices = models.PositiveSmallIntegerField(default=1)
    max_registered_devices = models.PositiveSmallIntegerField(default=1)
    member_only = models.BooleanField(default=False)
    guest_allowed = models.BooleanField(default=True)
    visible_to_staff = models.BooleanField(default=True)
    visible_to_customer = models.BooleanField(default=False)
    partner = models.ForeignKey(
        'InternetPartner', on_delete=models.PROTECT, null=True, blank=True, related_name='packages',
        verbose_name='شريك إنترنت خاص بهذه الباقة (اختياري)',
        help_text='ترك الحقل فارغاً يعني استخدام شريك الإنترنت الافتراضي.',
    )
    partner_share_percent = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        verbose_name='نسبة مشاركة خاصة بهذه الباقة (اختياري)',
        help_text='ترك الحقل فارغاً يعني استخدام النسبة الافتراضية للشريك الفعلي.',
    )
    notes = models.TextField(blank=True)
    backend_config = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(partner_share_percent__isnull=True) | (models.Q(partner_share_percent__gte=0) & models.Q(partner_share_percent__lte=100)), name='internet_package_share_percent_range'),
        ]

    def clean(self):
        errors = {}
        validity = bool(self.validity_value and self.validity_unit)
        if bool(self.validity_value) != bool(self.validity_unit): errors['validity_value'] = 'يجب تحديد قيمة ووحدة الصلاحية معاً.'
        if self.max_concurrent_devices < 1 or self.max_registered_devices < 1: errors['max_registered_devices'] = 'حد الأجهزة يجب أن يكون واحداً على الأقل.'
        if self.max_concurrent_devices > self.max_registered_devices: errors['max_concurrent_devices'] = 'حد الأجهزة المتزامنة لا يتجاوز حد الأجهزة المسجلة.'
        if self.member_only and self.guest_allowed: errors['guest_allowed'] = 'باقة الأعضاء فقط لا يمكن أن تسمح للزوار.'
        if self.access_mode == self.AccessMode.TIMED_SESSION and not (self.session_minutes_limit or self.duration_minutes): errors['session_minutes_limit'] = 'حد دقائق الجلسة مطلوب.'
        if self.access_mode in {self.AccessMode.VALIDITY_PASS, self.AccessMode.UNLIMITED} and not validity: errors['validity_value'] = 'الصلاحية مطلوبة.'
        if self.access_mode == self.AccessMode.ALLOWANCE and not self.total_minutes_limit: errors['total_minutes_limit'] = 'إجمالي الدقائق مطلوب.'
        if self.access_mode == self.AccessMode.UNLIMITED and self.total_minutes_limit: errors['total_minutes_limit'] = 'الباقة غير المحدودة لا تستخدم رصيد دقائق.'
        if self.access_mode == self.AccessMode.MEMBERSHIP_CREDIT:
            if not self.member_only or self.guest_allowed: errors['member_only'] = 'رصيد العضوية مخصص للأعضاء فقط.'
            if self.total_minutes_limit: errors['total_minutes_limit'] = 'رصيد العضوية يأتي من الاشتراك، لا من الباقة.'
        if self.daily_minutes_limit and self.total_minutes_limit and self.daily_minutes_limit > self.total_minutes_limit:
            errors['daily_minutes_limit'] = 'الحد اليومي لا يمكن أن يتجاوز إجمالي الدقائق.'
        if self.partner_id and not self.partner.active:
            errors['partner'] = 'لا يمكن تعيين شريك غير فعّال لهذه الباقة.'
        if (self.partner_share_percent is not None and not self.partner_id and
                not InternetPartner.objects.filter(active=True, is_default=True).exists()):
            errors['partner_share_percent'] = 'لا يمكن تحديد نسبة حصة دون شريك إنترنت فعّال.'
        if self.bandwidth_profile_id and not self.bandwidth_profile.is_active:
            errors['bandwidth_profile'] = 'لا يمكن استخدام ملف سرعة غير فعّال.'
        if errors: raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.access_mode == self.AccessMode.TIMED_SESSION and not self.session_minutes_limit and self.duration_minutes:
            self.session_minutes_limit = self.duration_minutes
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return _arabic_first(self, 'name_ar', 'name_en', fallback=str(self.public_code)[:8])


class InternetBandwidthProfile(TimeStampedModel):
    code = models.SlugField(max_length=50, unique=True)
    name = models.CharField(max_length=120)
    download_limit_kbps = models.PositiveIntegerField(null=True, blank=True)
    upload_limit_kbps = models.PositiveIntegerField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    router_profile_name = models.CharField(max_length=120, blank=True)
    def __str__(self): return self.name


class InternetPartner(TimeStampedModel):
    name = models.CharField(max_length=120)
    active = models.BooleanField(default=True)
    is_default = models.BooleanField(default=False)
    revenue_share_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0, validators=[MinValueValidator(0), MaxValueValidator(100)])
    users = models.ManyToManyField(settings.AUTH_USER_MODEL, through='InternetPartnerUser', related_name='internet_partners')

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(revenue_share_percent__gte=0) & models.Q(revenue_share_percent__lte=100), name='internet_partner_share_percent_range'),
            models.CheckConstraint(
                condition=models.Q(is_default=False) | models.Q(active=True),
                name='internet_partner_default_must_be_active',
            ),
            models.UniqueConstraint(
                fields=('is_default',), condition=models.Q(is_default=True),
                name='unique_default_internet_partner',
            ),
        ]

    def clean(self):
        if self.is_default and not self.active:
            raise ValidationError({'is_default': 'يجب أن يكون شريك الإنترنت الافتراضي فعالاً.'})

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self): return self.name


class InternetPartnerUser(TimeStampedModel):
    partner = models.ForeignKey(InternetPartner, on_delete=models.CASCADE)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    can_view_customer_phone = models.BooleanField(default=False)
    class Meta:
        constraints = [models.UniqueConstraint(fields=['partner', 'user'], name='unique_internet_partner_user')]


class InternetEntitlement(TimeStampedModel, PublicCodeModel):
    class Status(models.TextChoices):
        PENDING = 'pending', 'بانتظار التفعيل'
        ACTIVE = 'active', 'فعال'
        EXPIRED = 'expired', 'منتهي'
        CANCELLED = 'cancelled', 'ملغى'
        SUSPENDED = 'suspended', 'معلّق'
    class NetworkStatus(models.TextChoices):
        NOT_PROVISIONED = 'not_provisioned', 'غير مجهز'
        PROVISIONED = 'provisioned', 'مجهز'
        DISCONNECTED = 'disconnected', 'مفصول'
        PROVISION_ERROR = 'provision_error', 'خطأ تجهيز'

    member = models.ForeignKey(Member, on_delete=models.PROTECT, null=True, blank=True, related_name='internet_entitlements')
    visit = models.ForeignKey(HubVisit, on_delete=models.SET_NULL, null=True, blank=True, related_name='internet_entitlements')
    guest_name = models.CharField(max_length=120, blank=True)
    guest_phone = models.CharField(max_length=30, blank=True)
    package = models.ForeignKey(InternetPackage, on_delete=models.PROTECT, null=True, blank=True, related_name='entitlements')
    order = models.ForeignKey(Order, on_delete=models.SET_NULL, null=True, blank=True, related_name='internet_entitlements')
    payment = models.ForeignKey(Payment, on_delete=models.SET_NULL, null=True, blank=True, related_name='internet_entitlements')
    subscription = models.ForeignKey('members.MembershipSubscription', on_delete=models.PROTECT, null=True, blank=True, related_name='internet_entitlements')
    source_benefit_rule_id = models.PositiveBigIntegerField(null=True, blank=True)
    origin_type = models.CharField(max_length=30, default='direct_package')
    idempotency_key = models.CharField(max_length=100, null=True, blank=True, unique=True)
    sale_request_fingerprint = models.CharField(max_length=64, blank=True, editable=False)
    access_code = models.CharField(max_length=12, unique=True, editable=False)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    access_mode = models.CharField(max_length=24, choices=InternetPackage.AccessMode.choices)
    activation_policy = models.CharField(max_length=24, choices=InternetPackage.ActivationPolicy.choices)
    activated_at = models.DateTimeField(null=True, blank=True)
    valid_from = models.DateTimeField(null=True, blank=True)
    valid_until = models.DateTimeField(null=True, blank=True)
    validity_value = models.PositiveIntegerField(null=True, blank=True)
    validity_unit = models.CharField(max_length=12, choices=InternetPackage.ValidityUnit.choices, blank=True)
    session_minutes_limit = models.PositiveIntegerField(null=True, blank=True)
    total_minutes_allowed = models.PositiveIntegerField(null=True, blank=True)
    minutes_used = models.PositiveIntegerField(default=0)
    daily_minutes_limit = models.PositiveIntegerField(null=True, blank=True)
    bandwidth_profile_code = models.CharField(max_length=50, blank=True)
    max_concurrent_devices = models.PositiveSmallIntegerField(default=1)
    max_registered_devices = models.PositiveSmallIntegerField(default=1)
    network_backend = models.CharField(max_length=30, default='manual')
    network_status = models.CharField(max_length=30, choices=NetworkStatus.choices, default=NetworkStatus.NOT_PROVISIONED)
    external_network_identifier = models.CharField(max_length=120, blank=True)
    network_credential_encrypted = models.TextField(blank=True, editable=False)
    last_network_sync_at = models.DateTimeField(null=True, blank=True)
    last_network_error = models.TextField(blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='created_internet_entitlements')
    cancelled_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='cancelled_internet_entitlements')
    cancellation_reason = models.TextField(blank=True)
    lifecycle_reason = models.CharField(max_length=200, blank=True)
    partner = models.ForeignKey(InternetPartner, on_delete=models.PROTECT, null=True, blank=True, related_name='entitlements')
    partner_name_snapshot = models.CharField(max_length=120, blank=True)
    partner_share_percent_snapshot = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    gross_amount_syp = models.DecimalField(max_digits=14, decimal_places=2, default=0)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(gross_amount_syp__gte=0), name='internet_entitlement_gross_nonnegative'),
            models.CheckConstraint(condition=models.Q(partner_share_percent_snapshot__isnull=True) | (models.Q(partner_share_percent_snapshot__gte=0) & models.Q(partner_share_percent_snapshot__lte=100)), name='internet_entitlement_share_percent_range'),
            models.CheckConstraint(
                condition=(models.Q(total_minutes_allowed__isnull=True)
                           | models.Q(minutes_used__lte=models.F('total_minutes_allowed'))),
                name='internet_minutes_used_within_total',
            ),
        ]

    @property
    def minutes_remaining(self):
        return None if self.total_minutes_allowed is None else max(self.total_minutes_allowed - self.minutes_used, 0)

    def effective_status(self, at=None):
        from django.utils import timezone
        at = at or timezone.now()
        return self.Status.EXPIRED if self.status == self.Status.ACTIVE and self.valid_until and self.valid_until <= at else self.status

    @property
    def effective_status_label(self):
        return dict(self.Status.choices)[self.effective_status()]

    @property
    def is_effectively_active(self):
        return self.effective_status() == self.Status.ACTIVE

    @staticmethod
    def new_access_code():
        alphabet = '23456789ABCDEFGHJKMNPQRSTUVWXYZ'
        raw = ''.join(secrets.choice(alphabet) for _ in range(8))
        return raw[:4] + '-' + raw[4:]

    def save(self, *args, **kwargs):
        if not self.access_code:
            for _ in range(20):
                candidate = self.new_access_code()
                if not type(self).objects.filter(access_code=candidate).exists(): self.access_code = candidate; break
        return super().save(*args, **kwargs)


class InternetNetworkOperation(TimeStampedModel):
    """Durable, idempotent network side effect for an Internet entitlement."""
    class Operation(models.TextChoices):
        PROVISION = 'provision', 'Provision'
        REFRESH = 'refresh', 'Refresh'
        DEAUTHENTICATE = 'deauthenticate', 'Deauthenticate active sessions'
        DISCONNECT = 'disconnect', 'Disconnect'
        EXPIRE = 'expire', 'Expire'

    class Status(models.TextChoices):
        PENDING = 'pending', 'Pending'
        PROCESSING = 'processing', 'Processing'
        SUCCEEDED = 'succeeded', 'Succeeded'
        FAILED = 'failed', 'Failed'

    entitlement = models.ForeignKey(
        InternetEntitlement, on_delete=models.PROTECT, related_name='network_operations')
    operation = models.CharField(max_length=20, choices=Operation.choices)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    idempotency_key = models.CharField(max_length=180, unique=True)
    reason = models.CharField(max_length=200, blank=True)
    attempt_count = models.PositiveIntegerField(default=0)
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=500, blank=True)

    class Meta:
        indexes = [models.Index(fields=('status', 'next_attempt_at'), name='internet_netop_ready_idx')]


class InternetAccessDevice(TimeStampedModel):
    entitlement = models.ForeignKey(InternetEntitlement, on_delete=models.CASCADE, related_name='devices')
    device_mac = models.CharField(max_length=64)
    nickname = models.CharField(max_length=120, blank=True)
    first_seen_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(auto_now=True)
    is_active = models.BooleanField(default=True)
    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['entitlement', 'device_mac'], name='unique_entitlement_device'),
            models.UniqueConstraint(models.functions.Lower('device_mac'), 'entitlement', name='unique_entitlement_device_mac_ci'),
        ]

    def clean(self):
        from core.services.internet_access import normalize_mac_address
        self.device_mac = normalize_mac_address(self.device_mac)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)


class InternetRevenueShare(TimeStampedModel):
    entitlement = models.OneToOneField(InternetEntitlement, on_delete=models.PROTECT, related_name='revenue_share')
    partner = models.ForeignKey(InternetPartner, on_delete=models.PROTECT, related_name='revenue_shares')
    partner_name_snapshot = models.CharField(max_length=120, blank=True)
    package = models.ForeignKey(InternetPackage, on_delete=models.PROTECT, null=True, blank=True, related_name='revenue_shares')
    subscription = models.ForeignKey('members.MembershipSubscription', on_delete=models.PROTECT, null=True, blank=True, related_name='internet_revenue_shares')
    order = models.ForeignKey(Order, on_delete=models.SET_NULL, null=True, blank=True)
    payment = models.ForeignKey(Payment, on_delete=models.SET_NULL, null=True, blank=True)
    gross_amount_syp = models.DecimalField(max_digits=14, decimal_places=2)
    share_percent = models.DecimalField(max_digits=5, decimal_places=2)
    partner_amount_syp = models.DecimalField(max_digits=14, decimal_places=2)
    hub_amount_syp = models.DecimalField(max_digits=14, decimal_places=2)
    business_date = models.DateField()

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(share_percent__gte=0) & models.Q(share_percent__lte=100), name='internet_revenue_share_percent_range'),
            models.CheckConstraint(condition=models.Q(gross_amount_syp__gte=0), name='internet_revenue_share_gross_nonnegative'),
            models.CheckConstraint(condition=models.Q(partner_amount_syp__gte=0), name='internet_revenue_share_partner_nonnegative'),
            models.CheckConstraint(condition=models.Q(hub_amount_syp__gte=0), name='internet_revenue_share_hub_nonnegative'),
            models.CheckConstraint(condition=models.Q(partner_amount_syp=models.F('gross_amount_syp') - models.F('hub_amount_syp')), name='internet_revenue_share_arithmetic'),
        ]


class InternetRevenueShareAdjustment(TimeStampedModel):
    """Immutable commercial correction; this is not a second finance ledger."""
    revenue_share = models.ForeignKey(InternetRevenueShare, on_delete=models.PROTECT, related_name='adjustments')
    payment = models.ForeignKey(Payment, on_delete=models.PROTECT, null=True, blank=True)
    kind = models.CharField(max_length=24, choices=[('reversal', 'عكس'), ('refund', 'استرداد'), ('correction', 'تصحيح')])
    idempotency_key = models.CharField(max_length=120, unique=True)
    gross_delta_syp = models.DecimalField(max_digits=14, decimal_places=2)
    partner_delta_syp = models.DecimalField(max_digits=14, decimal_places=2)
    hub_delta_syp = models.DecimalField(max_digits=14, decimal_places=2)
    business_date = models.DateField()

    def save(self, *args, **kwargs):
        if self.pk and type(self).objects.filter(pk=self.pk).exists():
            raise ValidationError('تعديل حصة الإنترنت غير قابل للتعديل.')
        return super().save(*args, **kwargs)


class InternetSession(TimeStampedModel, PublicCodeModel):
    class SessionType(models.TextChoices):
        INTERNET = 'internet', 'إنترنت'
        WORKSPACE = 'workspace', 'مساحة العمل'
        MIXED = 'mixed', 'إنترنت ومساحة عمل'

    class BillingMode(models.TextChoices):
        PREPAID = 'prepaid', 'مسبق الدفع'
        OPEN_METERED = 'open_metered', 'جلسة مفتوحة حسب الوقت'
        FREE = 'free', 'مجاني'
        MANUAL = 'manual', 'يدوي'

    class Status(models.TextChoices):
        ACTIVE = 'active', 'فعالة'
        ENDED = 'ended', 'منتهية'
        CANCELLED = 'cancelled', 'ملغاة'
        UNPAID = 'unpaid', 'غير مدفوعة'
        BILLED = 'billed', 'مفروترة'
        PAID = 'paid', 'مدفوعة'

    class NetworkProvider(models.TextChoices):
        MANUAL = 'manual', 'يدوي'
        MIKROTIK = 'mikrotik', 'MikroTik'
        UNIFI = 'unifi', 'UniFi'
        RADIUS = 'radius', 'RADIUS'

    session_type = models.CharField(max_length=20, choices=SessionType.choices, default=SessionType.INTERNET, verbose_name='نوع الجلسة')
    member = models.ForeignKey(Member, on_delete=models.PROTECT, related_name='internet_sessions', null=True, blank=True)
    package = models.ForeignKey(InternetPackage, on_delete=models.PROTECT, related_name='sessions', null=True, blank=True)
    entitlement = models.ForeignKey(InternetEntitlement, on_delete=models.PROTECT, related_name='sessions', null=True, blank=True)
    visit = models.ForeignKey(HubVisit, on_delete=models.SET_NULL, related_name='internet_sessions', null=True, blank=True)
    customer_name = models.CharField(max_length=120, blank=True)
    customer_phone = models.CharField(max_length=30, blank=True)
    guest_name = models.CharField(max_length=120, blank=True)
    guest_phone = models.CharField(max_length=30, blank=True)
    billing_mode = models.CharField(max_length=20, choices=BillingMode.choices, default=BillingMode.OPEN_METERED)
    start_time = models.DateTimeField()
    end_time = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    actual_duration_minutes = models.PositiveIntegerField(null=True, blank=True)
    allowance_minutes_consumed = models.PositiveIntegerField(default=0)
    reserved_minutes = models.PositiveIntegerField(null=True, blank=True)
    authorized_minutes = models.PositiveIntegerField(null=True, blank=True)
    authorized_until = models.DateTimeField(null=True, blank=True)
    reservation_business_date = models.DateField(null=True, blank=True)
    overrun_minutes = models.PositiveIntegerField(default=0)
    duration_minutes = models.PositiveIntegerField(null=True, blank=True)
    rate_per_hour_syp = models.PositiveIntegerField(default=0)
    minimum_minutes = models.PositiveIntegerField(default=0)
    free_grace_minutes = models.PositiveIntegerField(default=0)
    rounding_increment_minutes = models.PositiveSmallIntegerField(default=15, choices=[(15, '15'), (30, '30'), (60, '60')], verbose_name='التقريب كل')
    minimum_charge_syp = models.PositiveIntegerField(default=0, verbose_name='الحد الأدنى للدفع')
    billable_minutes = models.PositiveIntegerField(default=0, verbose_name='المدة المحسوبة')
    member_minutes_used = models.PositiveIntegerField(default=0, verbose_name='دقائق العضو المستخدمة')
    member_credit_used_syp = models.PositiveIntegerField(default=0, verbose_name='رصيد العضو المستخدم')
    cancellation_reason = models.TextField(blank=True, verbose_name='سبب الإلغاء')
    daily_cap_syp = models.PositiveIntegerField(null=True, blank=True)
    calculated_total_syp = models.PositiveIntegerField(default=0)
    manual_total_syp = models.PositiveIntegerField(null=True, blank=True)
    override_reason = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)
    linked_order = models.ForeignKey(Order, on_delete=models.SET_NULL, related_name='internet_sessions', null=True, blank=True)
    linked_payment = models.ForeignKey(Payment, on_delete=models.SET_NULL, related_name='internet_sessions', null=True, blank=True)
    started_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, related_name='started_internet_sessions', null=True, blank=True)
    ended_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, related_name='ended_internet_sessions', null=True, blank=True)
    notes = models.TextField(blank=True)
    consumed = models.BooleanField(default=False)
    network_provider = models.CharField(max_length=20, choices=NetworkProvider.choices, default=NetworkProvider.MANUAL)
    access_code = models.CharField(max_length=120, blank=True)
    network_session_id = models.CharField(max_length=120, blank=True)
    device_mac = models.CharField(max_length=64, blank=True)
    ip_address = models.CharField(max_length=64, blank=True)
    bandwidth_profile = models.CharField(max_length=120, blank=True)
    network_status = models.CharField(max_length=120, blank=True)
    lifecycle_end_reason = models.CharField(max_length=200, blank=True)
    # Non-null only for billing sessions confirmed by staff at the manual desk.
    manual_start_key = models.UUIDField(null=True, unique=True, editable=False)
    manual_reviewed_at = models.DateTimeField(null=True, editable=False)
    manual_service_product = models.ForeignKey(
        Product, on_delete=models.PROTECT, null=True, editable=False, related_name='+',
    )

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(reserved_minutes__gte=0),
                                   name='internet_session_reserved_nonnegative'),
            models.CheckConstraint(condition=models.Q(authorized_minutes__gte=0),
                                   name='internet_session_authorized_nonnegative'),
            models.CheckConstraint(condition=models.Q(overrun_minutes__gte=0),
                                   name='internet_session_overrun_nonnegative'),
        ]

    @property
    def display_guest_name(self):
        return self.guest_name or self.customer_name

    @property
    def display_guest_phone(self):
        return self.guest_phone or self.customer_phone

    @property
    def effective_started_at(self):
        return self.started_at or self.start_time

    @property
    def effective_ended_at(self):
        return self.ended_at or self.end_time

    @property
    def effective_duration_minutes(self):
        return self.duration_minutes if self.duration_minutes is not None else self.actual_duration_minutes

    @property
    def payable_total_syp(self):
        return self.manual_total_syp if self.manual_total_syp is not None else self.calculated_total_syp

    @property
    def is_overdue(self):
        from django.utils import timezone
        return (self.status == self.Status.ACTIVE and self.authorized_until is not None
                and timezone.now() > self.authorized_until)

    def save(self, *args, **kwargs):
        if self.started_at is None and self.start_time is not None:
            self.started_at = self.start_time
        if self.start_time is None and self.started_at is not None:
            self.start_time = self.started_at
        if self.rounding_increment_minutes not in {15, 30, 60}:
            self.rounding_increment_minutes = 15
        if not self.guest_name and self.customer_name:
            self.guest_name = self.customer_name
        if not self.customer_name and self.guest_name:
            self.customer_name = self.guest_name
        if not self.guest_phone and self.customer_phone:
            self.guest_phone = self.customer_phone
        if not self.customer_phone and self.guest_phone:
            self.customer_phone = self.guest_phone
        super().save(*args, **kwargs)

    def __str__(self):
        customer = self.member or self.display_guest_name or self.display_guest_phone or 'زائر'
        package = self.package or self.get_billing_mode_display()
        started = self.effective_started_at
        stamp = started.strftime('%Y-%m-%d %H:%M') if started else 'بدون وقت'
        return f'{customer} — {package} — {stamp}'


class InternetUsageLedger(TimeStampedModel):
    """Finalized allowance minutes attributed to a configured local business day."""
    entitlement = models.ForeignKey(InternetEntitlement, on_delete=models.PROTECT,
                                    related_name='usage_ledger')
    session = models.ForeignKey(InternetSession, on_delete=models.PROTECT,
                                related_name='usage_ledger')
    business_date = models.DateField()
    minutes = models.PositiveIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['session', 'business_date'],
                                    name='unique_internet_session_usage_day'),
        ]


class Shift(TimeStampedModel, PublicCodeModel):
    cashbox = models.ForeignKey(FinancialAccount, on_delete=models.PROTECT, null=True, blank=True, related_name='shifts')
    opening_amount_syp = models.IntegerField(null=True, blank=True)
    counted_amount_syp = models.IntegerField(null=True, blank=True)
    opened_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='opened_shifts')
    closed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='closed_shifts', null=True, blank=True)
    opened_at = models.DateTimeField()
    closed_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f'وردية {self.opened_at:%Y-%m-%d %H:%M} — {self.opened_by}'


class ActivityLog(TimeStampedModel):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    action = models.CharField(max_length=120)
    details = models.JSONField(default=dict, blank=True)

    def __str__(self):
        actor = self.actor or 'النظام'
        stamp = self.created_at.strftime('%Y-%m-%d %H:%M') if self.created_at else ''
        return f'{stamp} — {actor} — {self.action}'


class SystemSetting(TimeStampedModel):
    # Additive finance-ledger rollout controls.  These deliberately remain
    # independent so operators can stop new ledger writes and immediately fall
    # back to the legacy projections without deleting ledger history.
    posting_ledger_writes_enabled = models.BooleanField(default=False, verbose_name='كتابة القيود المالية الجديدة')
    posting_dual_read_enabled = models.BooleanField(default=False, verbose_name='مقارنة القراءات القديمة والجديدة')
    posting_reports_enabled = models.BooleanField(default=False, verbose_name='استخدام القيود الجديدة في التقارير')
    customer_visits_enabled = models.BooleanField(default=False, verbose_name='تفعيل جلسات الزبائن في المنيو')
    customer_internet_self_service_enabled = models.BooleanField(default=False, verbose_name='تفعيل خدمة الإنترنت الذاتية للزبائن')
    fast_internet_staff_approval_required = models.BooleanField(default=True, db_default=True, verbose_name='اشتراط موافقة الموظف على الإنترنت السريع')
    fast_internet_approval_timeout_minutes = models.PositiveSmallIntegerField(default=30, db_default=30, verbose_name='مهلة طلب موافقة الإنترنت السريع بالدقائق')
    class Language(models.TextChoices):
        ARABIC = 'ar', 'العربية'
        ENGLISH = 'en', 'English'

    class DefaultOrderMode(models.TextChoices):
        DINE_IN = 'dine_in', 'طلب عام داخل المكان'
        TABLE = 'table', 'طلب طاولة'
        TAKEAWAY = 'takeaway', 'تيك أواي'

    class DefaultFulfillmentMode(models.TextChoices):
        INSIDE_SPACE = 'inside_space_general', 'طلب عام داخل المكان'
        TABLE = 'table', 'طاولة'
        DELIVERY = 'delivery', 'توصيل'
        TAKEAWAY = 'takeaway', 'تيك أواي'

    class DeliveryFeeMode(models.TextChoices):
        NONE = 'none', 'بدون رسوم'
        FIXED = 'fixed', 'رسوم ثابتة'
        MANUAL = 'manual', 'إدخال يدوي'

    class ButtonPaddingScale(models.TextChoices):
        COMPACT = 'compact', 'مضغوط'
        NORMAL = 'normal', 'عادي'
        LARGE = 'large', 'كبير'

    class InputSize(models.TextChoices):
        COMPACT = 'compact', 'مضغوط'
        NORMAL = 'normal', 'عادي'
        LARGE = 'large', 'كبير'

    class CardShadowLevel(models.TextChoices):
        NONE = 'none', 'بدون ظل'
        SOFT = 'soft', 'ظل خفيف'
        MEDIUM = 'medium', 'ظل متوسط'

    class UIDensity(models.TextChoices):
        COMPACT = 'compact', 'مضغوط'
        COMFORTABLE = 'comfortable', 'مريح'
        LARGE_TOUCH = 'large_touch', 'لمس كبير'

    class FontFallback(models.TextChoices):
        SYSTEM = 'system', 'خط النظام'
        ARABIC = 'arabic', 'عربي حديث'
        CLASSIC = 'classic', 'عربي تقليدي'

    class MenuLayoutPreset(models.TextChoices):
        DEFAULT_MASHARIB = 'default_masharib', 'مشاريب الافتراضي'
        MINIMAL_FAST = 'minimal_fast', 'سريع وبسيط'
        VISUAL_CARDS = 'visual_cards', 'بطاقات بصرية'
        COMPACT_LIST = 'compact_list', 'قائمة مضغوطة'
        TABLET_GRID = 'tablet_grid', 'شبكة تابلت'

    class MenuMobileLayout(models.TextChoices):
        LIST = 'list', 'قائمة'
        ONE_COLUMN_CARDS = 'one_column_cards', 'بطاقات عمود واحد'
        LARGE_IMAGE_CARDS = 'large_image_cards', 'بطاقات صور كبيرة'

    class ProductCardStyle(models.TextChoices):
        MINIMAL = 'minimal', 'بسيط'
        IMAGE_FIRST = 'image_first', 'الصورة أولاً'
        TEXT_FIRST = 'text_first', 'النص أولاً'
        COMPACT = 'compact', 'مضغوط'
        STORY_CARD = 'story_card', 'بطاقة قصة'

    class StickyCartStyle(models.TextChoices):
        BOTTOM_BAR = 'bottom_bar', 'شريط سفلي'
        FLOATING_BUTTON = 'floating_button', 'زر عائم'
        SIDEBAR_ON_DESKTOP = 'sidebar_on_desktop', 'جانبياً على سطح المكتب'

    class CartReviewPosition(models.TextChoices):
        BOTTOM = 'bottom', 'أسفل الصفحة'
        SIDEBAR_DESKTOP = 'sidebar_desktop', 'شريط جانبي على سطح المكتب'
        MODAL_DRAWER = 'modal_drawer', 'درج/نافذة للمراجعة'

    class StaffHomeLayout(models.TextChoices):
        GROUPED_CARDS = 'grouped_cards', 'بطاقات مجمّعة'
        COMPACT_GRID = 'compact_grid', 'شبكة مضغوطة'
        LARGE_TOUCH = 'large_touch', 'لمس كبير'

    class POSLayoutPreset(models.TextChoices):
        FAST_TOUCH = 'fast_touch', 'لمس سريع'
        IMAGE_GRID = 'image_grid', 'شبكة صور'
        COMPACT_LIST = 'compact_list', 'قائمة مضغوطة'
        TABLET_SPLIT = 'tablet_split', 'تقسيم تابلت'

    class POSCartPosition(models.TextChoices):
        BOTTOM = 'bottom', 'أسفل'
        SIDE = 'side', 'جانب'
        DRAWER = 'drawer', 'درج'

    class OrderBoardDensity(models.TextChoices):
        COMPACT = 'compact', 'مضغوط'
        NORMAL = 'normal', 'عادي'
        LARGE_TOUCH = 'large_touch', 'لمس كبير'

    class CashierLayout(models.TextChoices):
        SINGLE_COLUMN = 'single_column', 'عمود واحد'
        SUMMARY_SIDEBAR = 'summary_sidebar', 'ملخص جانبي'
        LARGE_PAYMENT = 'large_payment', 'دفع كبير'

    class CardStyle(models.TextChoices):
        SOFT = 'soft', 'ناعم'
        FLAT = 'flat', 'مسطح'
        BORDERED = 'bordered', 'بحدود'

    class PublicMenuLayout(models.TextChoices):
        COMFORTABLE = 'comfortable', 'مريح / بطاقات كبيرة'
        COMPACT = 'compact', 'مدمج'
        IMAGE_GRID = 'image_grid', 'شبكة صور'
        COMPACT_LIST = 'compact_list', 'قائمة تطبيق مدمجة'

    class MobileProductDensity(models.TextChoices):
        COMFORTABLE = 'comfortable', 'مريح'
        COMPACT = 'compact', 'مضغوط'

    class ProductImageRatio(models.TextChoices):
        SQUARE = '1_1', '1:1'
        FOUR_THREE = '4_3', '4:3'
        THREE_TWO = '3_2', '3:2'

    class InternetBillingMode(models.TextChoices):
        PREPAID = 'prepaid', 'مسبق الدفع'
        OPEN_METERED = 'open_metered', 'جلسة مفتوحة حسب الوقت'
        FREE = 'free', 'مجاني'
        MANUAL = 'manual', 'يدوي'


    class PrintDefaultTemplate(models.TextChoices):
        A4 = 'a4', 'A4'
        THERMAL = 'thermal', 'حراري'

    system_title_ar = models.CharField(max_length=160, default='نظام مشاريب', verbose_name='عنوان النظام بالعربية')
    system_title_en = models.CharField(max_length=160, default='Masharib System', verbose_name='عنوان النظام بالإنجليزية')
    public_brand_title_ar = models.CharField(max_length=160, default='مشاريب', verbose_name='اسم العلامة في المنيو')
    public_brand_title_en = models.CharField(max_length=160, default='Masharib', verbose_name='اسم العلامة بالإنجليزية')
    header_subtitle_ar = models.CharField(max_length=220, default='Hub Sueda • تشغيل يومي مرن', verbose_name='وصف الهيدر بالعربية')
    header_subtitle_en = models.CharField(max_length=220, default='Hub Sueda • flexible daily operations', verbose_name='وصف الهيدر بالإنجليزية')
    brand_logo_media = models.ForeignKey('catalog.MediaAsset', on_delete=models.SET_NULL, null=True, blank=True, related_name='brand_logo_settings', verbose_name='الشعار')
    brand_icon_media = models.ForeignKey('catalog.MediaAsset', on_delete=models.SET_NULL, null=True, blank=True, related_name='brand_icon_settings', verbose_name='الأيقونة')
    public_menu_banner_media = models.ForeignKey('catalog.MediaAsset', on_delete=models.SET_NULL, null=True, blank=True, related_name='public_menu_banner_settings', verbose_name='بانر المنيو')
    pos_logo_media = models.ForeignKey('catalog.MediaAsset', on_delete=models.SET_NULL, null=True, blank=True, related_name='pos_logo_settings', verbose_name='شعار نقطة البيع')
    receipt_logo_media = models.ForeignKey('catalog.MediaAsset', on_delete=models.SET_NULL, null=True, blank=True, related_name='receipt_logo_settings', verbose_name='شعار الإيصال')
    public_menu_title = models.CharField(max_length=160, blank=True, verbose_name='عنوان المنيو')
    public_menu_subtitle = models.CharField(max_length=240, blank=True, verbose_name='وصف المنيو')
    default_language = models.CharField(max_length=5, choices=Language.choices, default=Language.ARABIC, verbose_name='اللغة الافتراضية')
    delivery_enabled = models.BooleanField(default=False, verbose_name='تفعيل التوصيل')
    takeaway_enabled = models.BooleanField(default=False, verbose_name='تفعيل السفري')
    default_delivery_fee_syp = models.PositiveIntegerField(default=0, verbose_name='أجرة التوصيل الافتراضية')
    require_delivery_address = models.BooleanField(default=True, verbose_name='العنوان مطلوب للتوصيل')
    require_delivery_phone = models.BooleanField(default=True, verbose_name='رقم الهاتف مطلوب للتوصيل')
    allow_unpaid_delivery = models.BooleanField(default=True, verbose_name='السماح بطلبات توصيل غير مدفوعة')
    enable_delivery = models.BooleanField(default=False, verbose_name='تفعيل التوصيل', help_text='يبقى خيار التوصيل مخفياً في المنيو وPOS ما لم يتم تفعيله.')
    enable_takeaway = models.BooleanField(default=False, verbose_name='تفعيل التيك أواي', help_text='يبقى خيار التيك أواي مخفياً في المنيو وPOS ما لم يتم تفعيله.')
    enable_table_orders = models.BooleanField(default=True, verbose_name='تفعيل طلبات الطاولات')
    enable_general_in_space_orders = models.BooleanField(default=True, verbose_name='تفعيل الطلب العام داخل المكان')
    show_internal_order_uuid = models.BooleanField(default=False, verbose_name='إظهار رقم UUID الداخلي')
    default_order_mode = models.CharField(max_length=20, choices=DefaultOrderMode.choices, default=DefaultOrderMode.DINE_IN, verbose_name='وضع الطلب الافتراضي')
    default_fulfillment_mode = models.CharField(max_length=20, choices=DefaultFulfillmentMode.choices, default=DefaultFulfillmentMode.INSIDE_SPACE, verbose_name='وضع التنفيذ الافتراضي')
    require_phone_for_delivery = models.BooleanField(default=True, verbose_name='طلب الهاتف للتوصيل')
    require_address_for_delivery = models.BooleanField(default=True, verbose_name='طلب العنوان للتوصيل')
    delivery_fee_mode = models.CharField(max_length=20, choices=DeliveryFeeMode.choices, default=DeliveryFeeMode.NONE, verbose_name='طريقة رسوم التوصيل')
    fixed_delivery_fee_syp = models.PositiveIntegerField(default=0, verbose_name='رسوم التوصيل الثابتة')
    minimum_delivery_order_syp = models.PositiveIntegerField(default=0, verbose_name='الحد الأدنى لطلب التوصيل')
    delivery_working_hours_text = models.CharField(max_length=240, blank=True, verbose_name='ساعات عمل التوصيل')
    delivery_contact_phone = models.CharField(max_length=40, blank=True, verbose_name='هاتف التواصل للتوصيل')
    delivery_contact_whatsapp = models.CharField(max_length=40, blank=True, verbose_name='واتساب التوصيل')
    delivery_notes = models.TextField(blank=True, verbose_name='ملاحظات التوصيل')

    primary_color = models.CharField(max_length=20, default='#0f5f57', validators=[validate_hex_color], verbose_name='اللون الأساسي')
    header_color = models.CharField(max_length=20, default='#0f5f57', validators=[validate_hex_color], verbose_name='لون الهيدر')
    background_color = models.CharField(max_length=20, default='#f6f1e8', validators=[validate_hex_color], verbose_name='لون خلفية الصفحة')
    surface_color = models.CharField(max_length=20, default='#fffaf1', validators=[validate_hex_color], verbose_name='لون سطح البطاقات')
    card_background_color = models.CharField(max_length=20, default='#fffaf1', validators=[validate_hex_color], verbose_name='لون خلفية البطاقات')
    text_color = models.CharField(max_length=20, default='#262626', validators=[validate_hex_color], verbose_name='لون النص')
    muted_text_color = models.CharField(max_length=20, default='#6b6b6b', validators=[validate_hex_color], verbose_name='لون النص الثانوي')
    border_color = models.CharField(max_length=20, default='#ddd2c0', validators=[validate_hex_color], verbose_name='لون الحدود')
    button_color = models.CharField(max_length=20, default='#0f5f57', validators=[validate_hex_color], verbose_name='لون الأزرار')
    accent_color = models.CharField(max_length=20, default='#c88a2b', validators=[validate_hex_color], verbose_name='لون التمييز')
    secondary_surface_color = models.CharField(max_length=20, default='#f1ece3', validators=[validate_hex_color], verbose_name='لون السطح الثانوي')
    success_color = models.CharField(max_length=20, default='#287a57', validators=[validate_hex_color], verbose_name='لون النجاح')
    warning_color = models.CharField(max_length=20, default='#9a650f', validators=[validate_hex_color], verbose_name='لون التحذير')
    danger_color = models.CharField(max_length=20, default='#b4232f', validators=[validate_hex_color], verbose_name='لون الخطر')
    info_color = models.CharField(max_length=20, default='#27658a', validators=[validate_hex_color], verbose_name='لون المعلومات')

    base_font_size_px = models.PositiveIntegerField(default=18, validators=[MinValueValidator(13), MaxValueValidator(22)], verbose_name='حجم الخط الأساسي')
    heading_font_size_px = models.PositiveIntegerField(default=34, validators=[MinValueValidator(18), MaxValueValidator(44)], verbose_name='حجم العناوين')
    small_font_size_px = models.PositiveIntegerField(default=15, validators=[MinValueValidator(11), MaxValueValidator(20)], verbose_name='حجم الخط الصغير')
    button_font_size_px = models.PositiveIntegerField(default=16, validators=[MinValueValidator(13), MaxValueValidator(24)], verbose_name='حجم خط الأزرار')
    button_padding_scale = models.CharField(max_length=20, choices=ButtonPaddingScale.choices, default=ButtonPaddingScale.NORMAL, verbose_name='حجم حشوة الأزرار')
    input_size = models.CharField(max_length=20, choices=InputSize.choices, default=InputSize.NORMAL, verbose_name='حجم حقول الإدخال')
    border_radius_px = models.PositiveIntegerField(default=18, validators=[MinValueValidator(0), MaxValueValidator(32)], verbose_name='استدارة الزوايا')
    border_radius = models.PositiveIntegerField(default=18, validators=[MinValueValidator(0), MaxValueValidator(32)], verbose_name='استدارة الزوايا المختصرة')
    card_style = models.CharField(max_length=20, choices=CardStyle.choices, default=CardStyle.SOFT, verbose_name='نمط البطاقات')
    card_shadow_level = models.CharField(max_length=20, choices=CardShadowLevel.choices, default=CardShadowLevel.SOFT, verbose_name='ظل البطاقات')
    page_max_width_px = models.PositiveIntegerField(default=1200, validators=[MinValueValidator(360), MaxValueValidator(1600)], verbose_name='أقصى عرض للصفحة')
    ui_density = models.CharField(max_length=20, choices=UIDensity.choices, default=UIDensity.COMFORTABLE, verbose_name='كثافة الواجهة')
    custom_font_name = models.CharField(max_length=120, blank=True, verbose_name='اسم الخط المخصص')
    custom_font_file = models.FileField(upload_to='system/fonts/', blank=True, validators=[validate_font_upload], verbose_name='ملف الخط المخصص')
    font_fallback = models.CharField(max_length=20, choices=FontFallback.choices, default=FontFallback.ARABIC, verbose_name='الخط البديل')
    line_height_percent = models.PositiveSmallIntegerField(default=155, validators=[MinValueValidator(130), MaxValueValidator(190)], verbose_name='ارتفاع السطر (%)')
    small_control_radius_px = models.PositiveSmallIntegerField(default=6, validators=[MinValueValidator(0), MaxValueValidator(24)], verbose_name='استدارة التحكم الصغير')
    panel_radius_px = models.PositiveSmallIntegerField(default=10, validators=[MinValueValidator(0), MaxValueValidator(24)], verbose_name='استدارة اللوحة')
    button_radius_px = models.PositiveSmallIntegerField(default=6, validators=[MinValueValidator(0), MaxValueValidator(24)], verbose_name='استدارة الزر')
    border_width_px = models.PositiveSmallIntegerField(default=1, validators=[MinValueValidator(0), MaxValueValidator(3)], verbose_name='سماكة الحدود')
    control_height_px = models.PositiveSmallIntegerField(default=44, validators=[MinValueValidator(40), MaxValueValidator(60)], verbose_name='ارتفاع عناصر التحكم')
    sidebar_width_px = models.PositiveSmallIntegerField(default=270, validators=[MinValueValidator(220), MaxValueValidator(360)], verbose_name='عرض الشريط الجانبي')
    show_interface_icons = models.BooleanField(default=True, verbose_name='إظهار الأيقونات في الواجهة')
    enable_flat_shadows = models.BooleanField(default=False, verbose_name='تفعيل ظل وظيفي خفيف')
    sticky_header_enabled = models.BooleanField(default=False, verbose_name='تثبيت الهيدر')

    public_menu_layout = models.CharField(max_length=20, choices=PublicMenuLayout.choices, default=PublicMenuLayout.COMFORTABLE, verbose_name='تخطيط المنيو العام', help_text='قائمة تطبيق مدمجة تعرض المنتجات كسطور صغيرة لتسهيل التصفح على الموبايل.')
    mobile_product_density = models.CharField(max_length=20, choices=MobileProductDensity.choices, default=MobileProductDensity.COMPACT, verbose_name='كثافة العرض على الموبايل')
    product_image_ratio = models.CharField(max_length=10, choices=ProductImageRatio.choices, default=ProductImageRatio.FOUR_THREE, verbose_name='نسبة صور المنتجات')
    show_product_descriptions_mobile = models.BooleanField(default=False, verbose_name='إظهار وصف المنتج على الموبايل')
    show_banner_on_public_menu = models.BooleanField(default=True, verbose_name='إظهار بانر المنيو')
    menu_layout_preset = models.CharField(max_length=30, choices=MenuLayoutPreset.choices, default=MenuLayoutPreset.DEFAULT_MASHARIB, verbose_name='نمط تخطيط المنيو')
    menu_mobile_layout = models.CharField(max_length=30, choices=MenuMobileLayout.choices, default=MenuMobileLayout.ONE_COLUMN_CARDS, verbose_name='تخطيط الجوال للمنيو')
    menu_tablet_columns = models.PositiveSmallIntegerField(default=2, choices=[(1, '1'), (2, '2'), (3, '3')], verbose_name='أعمدة المنيو على التابلت')
    menu_desktop_columns = models.PositiveSmallIntegerField(default=3, choices=[(1, '1'), (2, '2'), (3, '3'), (4, '4')], verbose_name='أعمدة المنيو على سطح المكتب')
    product_card_style = models.CharField(max_length=30, choices=ProductCardStyle.choices, default=ProductCardStyle.IMAGE_FIRST, verbose_name='شكل بطاقة المنتج')
    show_public_header = models.BooleanField(default=True, verbose_name='إظهار هيدر المنيو العام')
    show_brand_name = models.BooleanField(default=True, verbose_name='إظهار اسم العلامة')
    show_header_subtitle = models.BooleanField(default=True, verbose_name='إظهار وصف الهيدر')
    show_table_banner = models.BooleanField(default=True, verbose_name='إظهار شريط الطاولة/المكان')
    show_section_chips = models.BooleanField(default=True, verbose_name='إظهار شرائح الأقسام')
    show_product_images = models.BooleanField(default=True, verbose_name='إظهار صور المنتجات')
    show_product_descriptions = models.BooleanField(default=True, verbose_name='إظهار وصف المنتجات')
    show_product_prices = models.BooleanField(default=True, verbose_name='إظهار الأسعار')
    show_product_badges = models.BooleanField(default=True, verbose_name='إظهار شارات المنتجات')
    show_modifier_summary = models.BooleanField(default=True, verbose_name='إظهار ملخص الخيارات')
    collapse_modifiers_by_default = models.BooleanField(default=True, verbose_name='طي خيارات المنتجات افتراضياً')
    show_item_notes = models.BooleanField(default=True, verbose_name='إظهار ملاحظات العناصر')
    show_customer_name_field = models.BooleanField(default=True, verbose_name='إظهار حقل اسم الزبون')
    show_customer_phone_field = models.BooleanField(default=True, verbose_name='إظهار حقل هاتف الزبون')
    show_general_note_field = models.BooleanField(default=True, verbose_name='إظهار حقل الملاحظة العامة')
    show_sticky_cart = models.BooleanField(default=True, verbose_name='إظهار السلة اللاصقة')
    sticky_cart_style = models.CharField(max_length=30, choices=StickyCartStyle.choices, default=StickyCartStyle.BOTTOM_BAR, verbose_name='شكل السلة اللاصقة')
    cart_review_position = models.CharField(max_length=30, choices=CartReviewPosition.choices, default=CartReviewPosition.BOTTOM, verbose_name='مكان مراجعة السلة')

    staff_home_layout = models.CharField(max_length=30, choices=StaffHomeLayout.choices, default=StaffHomeLayout.GROUPED_CARDS, verbose_name='تخطيط صفحة الفريق')
    pos_layout_preset = models.CharField(max_length=30, choices=POSLayoutPreset.choices, default=POSLayoutPreset.FAST_TOUCH, verbose_name='نمط نقطة البيع')
    pos_mobile_columns = models.PositiveSmallIntegerField(default=2, choices=[(1, '1'), (2, '2')], verbose_name='أعمدة POS على الجوال')
    pos_tablet_columns = models.PositiveSmallIntegerField(default=3, choices=[(1, '1'), (2, '2'), (3, '3')], verbose_name='أعمدة POS على التابلت')
    pos_desktop_columns = models.PositiveSmallIntegerField(default=4, choices=[(1, '1'), (2, '2'), (3, '3'), (4, '4')], verbose_name='أعمدة POS على سطح المكتب')
    pos_show_product_images = models.BooleanField(default=True, verbose_name='إظهار صور المنتجات في POS')
    pos_show_prices = models.BooleanField(default=True, verbose_name='إظهار الأسعار في POS')
    pos_show_section_chips = models.BooleanField(default=True, verbose_name='إظهار شرائح الأقسام في POS')
    pos_enable_search_bar = models.BooleanField(default=True, verbose_name='تفعيل شريط البحث في POS')
    pos_cart_position = models.CharField(max_length=20, choices=POSCartPosition.choices, default=POSCartPosition.SIDE, verbose_name='مكان سلة POS')
    order_board_density = models.CharField(max_length=20, choices=OrderBoardDensity.choices, default=OrderBoardDensity.NORMAL, verbose_name='كثافة لوحة الطلبات')
    cashier_layout = models.CharField(max_length=30, choices=CashierLayout.choices, default=CashierLayout.SINGLE_COLUMN, verbose_name='تخطيط الكاشير')
    class StockDeductionMode(models.TextChoices):
        DISABLED = 'disabled', 'معطّل'
        ON_ORDER_CREATED = 'on_order_created', 'عند إنشاء الطلب'
        ON_ITEM_SERVED = 'on_item_served', 'عند تسليم العنصر'
        ON_ORDER_PAID = 'on_order_paid', 'عند دفع الطلب'

    auto_deduct_inventory_on_sale = models.BooleanField(default=False, verbose_name='خصم المخزون عند البيع')
    stock_deduction_mode = models.CharField('وضع خصم المخزون', max_length=30, choices=StockDeductionMode.choices, default=StockDeductionMode.DISABLED)
    strict_stock_deduction = models.BooleanField('منع البيع عند نقص المخزون', default=False)


    receipt_business_name = models.CharField(max_length=160, blank=True, verbose_name='اسم المنشأة على الإيصال')
    receipt_footer_text = models.CharField(max_length=240, blank=True, default='شكراً لزيارتكم', verbose_name='نص أسفل الإيصال')
    receipt_show_qr = models.BooleanField(default=False, verbose_name='إظهار QR')
    receipt_show_logo = models.BooleanField(default=False, verbose_name='إظهار الشعار')
    thermal_receipt_width_mm = models.PositiveSmallIntegerField(default=80, validators=[MinValueValidator(50), MaxValueValidator(110)], verbose_name='عرض الإيصال الحراري')
    print_default_template = models.CharField(max_length=20, choices=PrintDefaultTemplate.choices, default=PrintDefaultTemplate.A4, verbose_name='قالب الطباعة الافتراضي')

    internet_metered_enabled = models.BooleanField(default=True, verbose_name='تفعيل المحاسبة حسب الوقت')
    manual_internet_enabled = models.BooleanField(
        default=False, db_default=False, verbose_name='إدارة الإنترنت يدوياً من هَبّ',
    )
    allow_unpaid_sessions = models.BooleanField(default=True, verbose_name='السماح بجلسات غير مدفوعة')
    default_workspace_product = models.ForeignKey(Product, on_delete=models.SET_NULL, null=True, blank=True, related_name='workspace_setting_profiles', verbose_name='منتج مساحة العمل الافتراضي')
    default_internet_billing_mode = models.CharField(max_length=20, choices=InternetBillingMode.choices, default=InternetBillingMode.OPEN_METERED, verbose_name='وضع فوترة الإنترنت الافتراضي')
    default_rate_per_hour_syp = models.PositiveIntegerField(default=0, verbose_name='سعر الساعة الافتراضي للإنترنت/العمل')
    default_minimum_minutes = models.PositiveIntegerField(default=30, verbose_name='الحد الأدنى الافتراضي للدقائق')
    default_rounding_increment_minutes = models.PositiveSmallIntegerField(default=15, choices=[(15, '15'), (30, '30'), (60, '60')], verbose_name='التقريب كل')
    default_minimum_charge_syp = models.PositiveIntegerField(default=0, verbose_name='الحد الأدنى للدفع')
    default_free_grace_minutes = models.PositiveIntegerField(default=0, verbose_name='دقائق السماح المجانية الافتراضية')
    default_daily_cap_syp = models.PositiveIntegerField(null=True, blank=True, verbose_name='السقف اليومي الافتراضي')
    allow_guest_internet_sessions = models.BooleanField(default=True, verbose_name='السماح بجلسات الزوار')
    allow_member_internet_sessions = models.BooleanField(default=True, verbose_name='السماح بجلسات الأعضاء')
    auto_create_order_for_metered_sessions = models.BooleanField(default=True, verbose_name='إنشاء طلب تلقائي للجلسات المحسوبة')
    internet_service_product = models.ForeignKey(Product, on_delete=models.SET_NULL, null=True, blank=True, related_name='internet_setting_profiles', verbose_name='منتج الإنترنت الافتراضي')
    require_phone_for_guest_session = models.BooleanField(default=False, verbose_name='طلب هاتف الزائر عند بدء الجلسة')


    SAFE_COLOR_DEFAULTS = {
        'primary_color': '#0f5f57',
        'header_color': '#0f5f57',
        'button_color': '#0f5f57',
        'accent_color': '#c88a2b',
        'background_color': '#f6f1e8',
        'surface_color': '#fffaf1',
        'card_background_color': '#fffaf1',
        'text_color': '#262626',
        'muted_text_color': '#6b6b6b',
        'border_color': '#ddd2c0',
        'secondary_surface_color': '#f1ece3',
        'success_color': '#287a57',
        'warning_color': '#9a650f',
        'danger_color': '#b4232f',
        'info_color': '#27658a',
    }
    SAFE_NUMBER_DEFAULTS = {
        'border_radius_px': (18, 0, 40),
        'border_radius': (18, 0, 40),
        'base_font_size_px': (18, 12, 22),
        'heading_font_size_px': (34, 18, 40),
        'small_font_size_px': (15, 11, 20),
        'button_font_size_px': (16, 12, 24),
        'page_max_width_px': (1200, 360, 1600),
        'line_height_percent': (155, 130, 190),
        'small_control_radius_px': (6, 0, 24),
        'panel_radius_px': (10, 0, 24),
        'button_radius_px': (6, 0, 24),
        'border_width_px': (1, 0, 3),
        'control_height_px': (44, 40, 60),
        'sidebar_width_px': (270, 220, 360),
    }
    SAFE_HEX_COLOR_RE = re.compile(r'^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$')

    def delete(self, *args, **kwargs):
        result = super().delete(*args, **kwargs)
        from .settings_helpers import get_system_settings
        get_system_settings.cache_clear()
        return result

    @classmethod
    def safe_color_value(cls, value, fallback):
        value = str(value or '').strip()
        if cls.SAFE_HEX_COLOR_RE.fullmatch(value):
            return value
        return fallback

    @staticmethod
    def safe_int_value(value, fallback, minimum, maximum):
        try:
            if isinstance(value, str):
                value = value.strip()
                if not re.fullmatch(r'-?\d+', value):
                    return fallback
            number = int(value)
        except (TypeError, ValueError, OverflowError):
            return fallback
        return min(max(number, minimum), maximum)

    @staticmethod
    def safe_choice_value(value, allowed, fallback):
        value = str(value or '').strip()
        return value if value in allowed else fallback

    @staticmethod
    def safe_css_identifier(value, fallback, allowed=None):
        value = str(value or '').strip()
        if allowed is not None and value not in allowed:
            return fallback
        if re.fullmatch(r'[a-z0-9_-]+', value):
            return value
        return fallback

    def _safe_color_field(self, field_name):
        return self.safe_color_value(getattr(self, field_name, ''), self.SAFE_COLOR_DEFAULTS[field_name])

    def _safe_number_field(self, field_name):
        fallback, minimum, maximum = self.SAFE_NUMBER_DEFAULTS[field_name]
        return self.safe_int_value(getattr(self, field_name, None), fallback, minimum, maximum)

    @property
    def safe_primary_color(self):
        return self._safe_color_field('primary_color')

    @property
    def safe_header_color(self):
        return self._safe_color_field('header_color')

    @property
    def safe_button_color(self):
        return self._safe_color_field('button_color')

    @property
    def safe_accent_color(self):
        return self._safe_color_field('accent_color')

    @property
    def safe_background_color(self):
        return self._safe_color_field('background_color')

    @property
    def safe_surface_color(self):
        return self.safe_color_value(getattr(self, 'surface_color', ''), self.SAFE_COLOR_DEFAULTS['surface_color'])

    @property
    def safe_card_background_color(self):
        return self.safe_color_value(getattr(self, 'card_background_color', ''), self.safe_surface_color)

    @property
    def safe_text_color(self):
        return self._safe_color_field('text_color')

    @property
    def safe_muted_text_color(self):
        return self._safe_color_field('muted_text_color')

    @property
    def safe_border_color(self):
        return self._safe_color_field('border_color')

    @property
    def safe_secondary_surface_color(self): return self._safe_color_field('secondary_surface_color')
    @property
    def safe_success_color(self): return self._safe_color_field('success_color')
    @property
    def safe_warning_color(self): return self._safe_color_field('warning_color')
    @property
    def safe_danger_color(self): return self._safe_color_field('danger_color')
    @property
    def safe_info_color(self): return self._safe_color_field('info_color')

    @property
    def safe_font_stack(self):
        stacks = {
            self.FontFallback.SYSTEM: 'system-ui,-apple-system,"Segoe UI",Arial,sans-serif',
            self.FontFallback.ARABIC: 'Tahoma,"Noto Sans Arabic","Segoe UI",Arial,sans-serif',
            self.FontFallback.CLASSIC: '"Noto Naskh Arabic",Tahoma,Arial,sans-serif',
        }
        return stacks.get(self.font_fallback, stacks[self.FontFallback.ARABIC])

    @property
    def safe_theme_numbers(self):
        return {name: self._safe_number_field(name) for name in (
            'line_height_percent', 'small_control_radius_px', 'panel_radius_px',
            'button_radius_px', 'border_width_px', 'control_height_px', 'sidebar_width_px',
        )}

    @property
    def safe_border_radius_px(self):
        return self._safe_number_field('border_radius_px')

    @property
    def safe_base_font_size_px(self):
        return self._safe_number_field('base_font_size_px')

    @property
    def safe_heading_font_size_px(self):
        return self._safe_number_field('heading_font_size_px')

    @property
    def safe_small_font_size_px(self):
        return self._safe_number_field('small_font_size_px')

    @property
    def safe_button_font_size_px(self):
        return self._safe_number_field('button_font_size_px')

    @property
    def safe_page_max_width_px(self):
        return self._safe_number_field('page_max_width_px')

    @property
    def safe_card_style(self):
        return self.safe_choice_value(self.card_style, set(self.CardStyle.values), self.CardStyle.SOFT)

    @property
    def safe_public_menu_layout(self):
        return self.safe_choice_value(self.public_menu_layout, set(self.PublicMenuLayout.values), self.PublicMenuLayout.COMFORTABLE)

    @property
    def safe_mobile_product_density(self):
        return self.safe_choice_value(self.mobile_product_density, set(self.MobileProductDensity.values), self.MobileProductDensity.COMPACT)

    @property
    def safe_product_image_ratio(self):
        return self.safe_choice_value(self.product_image_ratio, set(self.ProductImageRatio.values), self.ProductImageRatio.FOUR_THREE)

    @property
    def safe_product_image_ratio_css(self):
        return {'1_1': '1 / 1', '4_3': '4 / 3', '3_2': '3 / 2'}.get(self.safe_product_image_ratio, '4 / 3')

    @property
    def safe_button_padding_scale(self):
        return self.safe_choice_value(self.button_padding_scale, set(self.ButtonPaddingScale.values), self.ButtonPaddingScale.NORMAL)

    @property
    def safe_input_size(self):
        return self.safe_choice_value(self.input_size, set(self.InputSize.values), self.InputSize.NORMAL)

    @property
    def safe_card_shadow_level(self):
        return self.safe_choice_value(self.card_shadow_level, set(self.CardShadowLevel.values), self.CardShadowLevel.SOFT)

    @property
    def safe_ui_density(self):
        return self.safe_choice_value(self.ui_density, set(self.UIDensity.values), self.UIDensity.COMFORTABLE)

    @property
    def safe_custom_font_name(self):
        name = str(self.custom_font_name or '').strip() or 'HubCustomFont'
        return name if re.fullmatch(r'[\w \-]+', name, flags=re.ASCII) else 'HubCustomFont'

    def _preferred_custom_font_name(self):
        if not self.custom_font_file:
            return ''
        name = self.custom_font_file.name
        if not name:
            return ''
        if Path(name).suffix.lower() == '.woff2':
            return name
        woff2_name = str(Path(name).with_suffix('.woff2'))
        try:
            if self.custom_font_file.storage.exists(woff2_name):
                return woff2_name
        except (OSError, ValueError, FileNotFoundError):
            pass
        return name

    @property
    def safe_custom_font_url(self):
        name = self._preferred_custom_font_name()
        if not name:
            return ''
        try:
            if not self.custom_font_file.storage.exists(name):
                return ''
            url = self.custom_font_file.storage.url(name)
            return url if str(url).startswith('/') else ''
        except Exception:
            return ''



    @staticmethod
    def _safe_media_url(media):
        if not media:
            return ''
        try:
            return media.safe_url or ''
        except Exception:
            return ''

    def _branding_media_url(self, field_name, fallback=''):
        try:
            media = getattr(self, field_name, None)
        except Exception:
            media = None
        return self._safe_media_url(media) or fallback or ''

    @property
    def brand_logo_url(self):
        return self._branding_media_url('brand_logo_media')

    @property
    def brand_icon_url(self):
        return self._branding_media_url('brand_icon_media')

    @property
    def public_menu_banner_url(self):
        return self._branding_media_url('public_menu_banner_media')

    @property
    def pos_logo_url(self):
        return self._branding_media_url('pos_logo_media', fallback=self.brand_logo_url)

    @property
    def receipt_logo_url(self):
        return self._branding_media_url('receipt_logo_media', fallback=self.brand_logo_url)

    @property
    def image_ratio_css(self):
        return self.safe_product_image_ratio_css

    @property
    def effective_delivery_enabled(self):
        return self.delivery_enabled or self.enable_delivery

    @property
    def effective_takeaway_enabled(self):
        return self.takeaway_enabled or self.enable_takeaway

    class Meta:
        verbose_name = 'إعدادات النظام'
        verbose_name_plural = 'إعدادات النظام'

    def __str__(self):
        return self.system_title_ar or self.system_title_en

    def save(self, *args, **kwargs):
        if self.delivery_enabled:
            self.enable_delivery = True
        if self.takeaway_enabled:
            self.enable_takeaway = True
        if self.default_delivery_fee_syp and not self.fixed_delivery_fee_syp:
            self.fixed_delivery_fee_syp = self.default_delivery_fee_syp
        if self.default_fulfillment_mode == self.DefaultFulfillmentMode.DELIVERY and not self.effective_delivery_enabled:
            self.default_fulfillment_mode = self.DefaultFulfillmentMode.INSIDE_SPACE
        if self.default_fulfillment_mode == self.DefaultFulfillmentMode.TAKEAWAY and not self.effective_takeaway_enabled:
            self.default_fulfillment_mode = self.DefaultFulfillmentMode.INSIDE_SPACE
        self.fixed_delivery_fee_syp = max(self.fixed_delivery_fee_syp or 0, 0)
        self.card_background_color = self.surface_color or self.card_background_color
        self.border_radius_px = self.border_radius if self.border_radius is not None else self.border_radius_px
        self.minimum_delivery_order_syp = max(self.minimum_delivery_order_syp or 0, 0)
        if not self.pk and SystemSetting.objects.exists():
            self.pk = SystemSetting.objects.order_by('-updated_at', '-pk').first().pk
        super().save(*args, **kwargs)
        # Make admin/API theme changes visible immediately without deployment.
        from .settings_helpers import get_system_settings
        get_system_settings.cache_clear()

    def available_fulfillment_modes(self, include_table=True):
        modes = [Order.FulfillmentMode.INSIDE_SPACE]
        if include_table and self.enable_table_orders:
            modes.append(Order.FulfillmentMode.TABLE)
        if self.effective_delivery_enabled:
            modes.append(Order.FulfillmentMode.DELIVERY)
        if self.effective_takeaway_enabled:
            modes.append(Order.FulfillmentMode.TAKEAWAY)
        return modes

    @property
    def safe_default_fulfillment_mode(self):
        mode = self.default_fulfillment_mode or self.DefaultFulfillmentMode.INSIDE_SPACE
        if mode == self.DefaultFulfillmentMode.DELIVERY and not self.effective_delivery_enabled:
            return Order.FulfillmentMode.INSIDE_SPACE
        if mode == self.DefaultFulfillmentMode.TAKEAWAY and not self.effective_takeaway_enabled:
            return Order.FulfillmentMode.INSIDE_SPACE
        return mode

    @property
    def custom_font_format(self):
        name = self._preferred_custom_font_name()
        ext = Path(name).suffix.lower().lstrip('.') if name else ''
        return 'truetype' if ext == 'ttf' else ('opentype' if ext == 'otf' else ext or 'woff2')

    @property
    def system_title(self):
        return self.system_title_ar if self.default_language == self.Language.ARABIC else (self.system_title_en or self.system_title_ar)

    @property
    def public_brand_title(self):
        return self.public_brand_title_ar if self.default_language == self.Language.ARABIC else (self.public_brand_title_en or self.public_brand_title_ar)

    @property
    def header_subtitle(self):
        return self.header_subtitle_ar if self.default_language == self.Language.ARABIC else (self.header_subtitle_en or self.header_subtitle_ar)

    @property
    def menu_mobile_layout_class(self):
        if self.safe_choice_value(self.menu_mobile_layout, set(self.MenuMobileLayout.values), self.MenuMobileLayout.ONE_COLUMN_CARDS) == self.MenuMobileLayout.LIST:
            return 'layout-list'
        return 'layout-grid-1'

    @property
    def menu_tablet_layout_class(self):
        return f'layout-tablet-{self.safe_int_value(self.menu_tablet_columns, 2, 1, 3)}'

    @property
    def menu_desktop_layout_class(self):
        return f'layout-grid-{self.safe_int_value(self.menu_desktop_columns, 3, 1, 4)}'

    @property
    def product_card_style_class(self):
        style = self.safe_choice_value(self.product_card_style, set(self.ProductCardStyle.values), self.ProductCardStyle.IMAGE_FIRST)
        return f'card-{style.replace("_", "-")}'

    @property
    def pos_mobile_layout_class(self):
        return f'layout-grid-{self.safe_int_value(self.pos_mobile_columns, 2, 1, 2)}'

    @property
    def pos_tablet_layout_class(self):
        return f'layout-tablet-{self.safe_int_value(self.pos_tablet_columns, 3, 1, 3)}'

    @property
    def pos_desktop_layout_class(self):
        return f'layout-grid-{self.safe_int_value(self.pos_desktop_columns, 4, 1, 4)}'


class PageSetting(TimeStampedModel):
    key = models.SlugField(max_length=80, unique=True)
    title_ar = models.CharField(max_length=160)
    title_en = models.CharField(max_length=160, blank=True)
    subtitle_ar = models.CharField(max_length=240, blank=True)
    subtitle_en = models.CharField(max_length=240, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name = 'تسمية صفحة'
        verbose_name_plural = 'تسميات الصفحات'

    def __str__(self):
        return self.title_ar or self.title_en or self.key

    def title_for_language(self, language='ar', fallback=''):
        if language == 'en':
            return self.title_en or self.title_ar or fallback
        return self.title_ar or self.title_en or fallback

    def subtitle_for_language(self, language='ar', fallback=''):
        if language == 'en':
            return self.subtitle_en or self.subtitle_ar or fallback
        return self.subtitle_ar or self.subtitle_en or fallback


class HomepageFeature(TimeStampedModel):
    """One optional editorial slot; publication never overrides source visibility."""
    class SourceKind(models.TextChoices):
        EVENT = 'event', 'فعالية'
        PROGRAM = 'program', 'برنامج'
        PARTICIPATION = 'participation', 'مشاركة ضيف'
        EVERGREEN = 'evergreen', 'تعريف بالمكان'

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    source_kind = models.CharField(max_length=20, choices=SourceKind.choices, default=SourceKind.EVERGREEN)
    event = models.ForeignKey('events.Event', null=True, blank=True, on_delete=models.SET_NULL)
    program = models.ForeignKey('members.Program', null=True, blank=True, on_delete=models.SET_NULL)
    participation = models.ForeignKey('vendors.VendorParticipation', null=True, blank=True, on_delete=models.SET_NULL)
    enabled = models.BooleanField(default=False)
    is_published = models.BooleanField(default=False)
    starts_at = models.DateTimeField(null=True, blank=True, help_text='Inclusive; blank means no scheduled start.')
    ends_at = models.DateTimeField(null=True, blank=True, help_text='Exclusive; blank means no scheduled end.')
    summary_ar = models.CharField(max_length=300, blank=True)
    image = models.ForeignKey('catalog.MediaAsset', null=True, blank=True, on_delete=models.SET_NULL,
                              help_text='Publishing this feature explicitly approves this image for public display.')

    class Meta:
        verbose_name = 'المحتوى البارز للرئيسية'
        verbose_name_plural = 'المحتوى البارز للرئيسية'
        constraints = [
            models.CheckConstraint(condition=Q(id=1), name='homepage_feature_single_slot'),
            models.CheckConstraint(condition=Q(starts_at__isnull=True) | Q(ends_at__isnull=True)
                                   | Q(ends_at__gt=models.F('starts_at')), name='homepage_feature_valid_window'),
            # Missing references are allowed after SET_NULL, and fail closed on
            # reads. Incompatible references can never silently change source.
            models.CheckConstraint(condition=(
                Q(source_kind='event', program__isnull=True, participation__isnull=True)
                | Q(source_kind='program', event__isnull=True, participation__isnull=True)
                | Q(source_kind='participation', event__isnull=True, program__isnull=True)
                | Q(source_kind='evergreen', event__isnull=True, program__isnull=True, participation__isnull=True)
            ), name='homepage_feature_source_shape'),
        ]

    def __str__(self):
        return 'المحتوى البارز للرئيسية'

    def clean(self):
        super().clean()
        errors = {}
        reference = {'event': 'event', 'program': 'program', 'participation': 'participation'}.get(self.source_kind)
        if reference and not getattr(self, reference + '_id'):
            errors[reference] = 'اختر المصدر المطلوب.'
        for field in ('event', 'program', 'participation'):
            if field != reference and getattr(self, field + '_id'):
                errors[field] = 'اختر مرجعاً واحداً يطابق نوع المصدر.'
        if self.starts_at and self.ends_at and self.ends_at <= self.starts_at:
            errors['ends_at'] = 'يجب أن تكون النهاية بعد البداية.'
        if self.image_id and self.image.media_type not in {'image', 'gif'}:
            errors['image'] = 'اختر صورة أو صورة متحركة.'
        if errors:
            raise ValidationError(errors)


class GuestJourney(models.Model):
    """Short-lived funnel observations. No device ID, referrer, phone or query text."""
    token = models.UUIDField(primary_key=True, editable=False)
    business_date = models.DateField(db_index=True)
    channel = models.CharField(max_length=16)
    visit_intent = models.BooleanField(default=False)
    takeaway = models.BooleanField(default=False)
    order = models.OneToOneField(Order, null=True, on_delete=models.SET_NULL)
