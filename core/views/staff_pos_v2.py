"""Launch-ready POS view.

Product visibility and orderability use the public menu fields as the canonical
source for both the customer menu and Staff POS. Specialized workflows such as
Internet remain outside the ordinary product-card catalog.
"""

from django.db.models import Max, Q, Prefetch
from django.shortcuts import redirect, render
from django.utils import timezone

from accounts.permissions import require_staff_capability
from core.models import ActivityLog, HubVisit, Member, Order, OrderItem, Product, TableArea
from core.settings_helpers import get_page_setting, get_system_settings
from core.services.visits import customer_visit_queryset
from core.views_legacy import (
    _create_order_from_selected_items,
    _order_location_note,
    _section_products_for_ordering,
    _selected_order_items_from_post,
    _subtotal_for_selected,
    _validate_delivery_details,
    _validate_fulfillment_mode,
    _validate_phone_input,
)
from members.services import get_active_member_context
from core.services.visit_settlement import visit_financials


def _pos_catalog():
    """Return the canonical menu-visible/orderable catalog for Staff POS.

    ``visible_on_qr`` and ``orderable_on_qr`` are the single product-level
    visibility/orderability controls used by both the public menu and POS.
    Unsectioned products remain omitted because the public menu omits them too.
    Bound Internet products are excluded because Internet uses its dedicated
    account/session workflow rather than ordinary product cards.
    """

    section_products = _section_products_for_ordering(
        product_filter={
            'is_available': True,
            'visible_on_qr': True,
            'orderable_on_qr': True,
        },
        section_filter={'visible_on_qr': True},
        include_unsectioned=False,
        media_filter={'display_on_pos': True},
    )
    visible_sections = []
    for section, section_items in section_products:
        ordinary_items = [
            product
            for product in section_items
            if product.product_type != Product.ProductType.INTERNET
        ]
        if ordinary_items:
            visible_sections.append((section, ordinary_items))
    return visible_sections


@require_staff_capability('pos')
def staff_pos(request):
    tables = TableArea.objects.select_related('room').order_by('room__name_ar', 'name_ar')
    section_products = _pos_catalog()
    products = [product for _section, section_items in section_products for product in section_items]

    member_query = request.GET.get('member_q', '').strip()
    member_rows = []
    if member_query:
        member_rows = list(
            Member.objects.filter(Q(name_ar__icontains=member_query) | Q(phone__icontains=member_query))
            .order_by('-created_at')[:8]
        )

    settings = get_system_settings()
    requested_visit = (
        customer_visit_queryset(HubVisit.objects.select_related('table')).filter(
            public_code=request.GET.get('visit'),
            status=HubVisit.Status.OPEN,
        ).first()
        if request.GET.get('visit') else None
    )
    requested_table_id = str(requested_visit.table_id) if requested_visit and requested_visit.table_id else ''
    initial_form_values = (
        {
            'table_id': requested_table_id,
            'fulfillment_mode': (
                Order.FulfillmentMode.TABLE
                if requested_table_id
                else Order.FulfillmentMode.INSIDE_SPACE
            ),
        }
        if requested_visit else {}
    )
    open_visits = list(
        customer_visit_queryset(HubVisit.objects.filter(status=HubVisit.Status.OPEN))
        .select_related('table')
        .prefetch_related(Prefetch(
            'orders', queryset=Order.objects.exclude(status=Order.Status.CANCELLED)
            .prefetch_related('items', 'payments', 'discounts'),
            to_attr='pos_orders',
        )).order_by('-last_activity_at')[:100]
    )
    if requested_visit and all(row.pk != requested_visit.pk for row in open_visits):
        requested_visit.pos_orders = list(requested_visit.orders.exclude(
            status=Order.Status.CANCELLED,
        ).prefetch_related('items', 'payments', 'discounts'))
        open_visits.append(requested_visit)
    for row in open_visits:
        row.pos_remaining_syp = visit_financials(row, orders=row.pos_orders)['remaining']

    # Link to the canonical card. No duplicate fields or bypass of modifier rules.
    available = {product.pk: product for product in products}
    recent_ids = (OrderItem.objects.filter(order__entered_by=request.user, product_id__in=available)
                  .exclude(order__status=Order.Status.CANCELLED)
                  .exclude(prep_status=OrderItem.PrepStatus.CANCELLED)
                  .values('product_id').annotate(last_used=Max('order__created_at'))
                  .order_by('-last_used', 'product_id').values_list('product_id', flat=True)[:5])
    context = {
        'recent_products': [available[pk] for pk in recent_ids],
        'section_products': section_products,
        'tables': tables,
        'member_query': member_query,
        'member_rows': member_rows,
        'settings': settings,
        'open_visits': open_visits,
        'selected_visit_id': str(requested_visit.pk) if requested_visit else '',
        'selected_table_id': requested_table_id,
        'form_values': initial_form_values,
        'page_setting': get_page_setting(
            'staff_pos',
            'نقطة البيع',
            'POS',
            'إدخال طلبات داخل المكان أو على الطاولات.',
            'Create table or in-space orders.',
        ),
    }

    if request.method == 'POST':
        selected, validation_errors = _selected_order_items_from_post(request, products)
        table = None
        table_id = request.POST.get('table_id', '').strip()
        if table_id and not table_id.isdigit():
            validation_errors.append('الطاولة المحددة غير صالحة.')
        elif table_id:
            table = TableArea.objects.filter(pk=int(table_id)).first()
            if table is None:
                validation_errors.append('الطاولة المحددة غير صالحة.')

        visit_id = request.POST.get('visit_id', '').strip()
        visit = (
            customer_visit_queryset(HubVisit.objects.select_related('table')).filter(
                pk=visit_id,
                status=HubVisit.Status.OPEN,
            ).first()
            if visit_id.isdigit() else None
        )
        if visit_id and visit_id != 'separate' and visit is None:
            validation_errors.append('الجلسة المحددة غير صالحة أو مغلقة.')
        if table and not visit and visit_id != 'separate':
            if customer_visit_queryset(HubVisit.objects.filter(
                table=table, status=HubVisit.Status.OPEN,
            )).exists():
                validation_errors.append(
                    'لهذه الطاولة حساب مفتوح. اختر فاتورته أو أكّد إنشاء حساب منفصل.'
                )

        if visit:
            # The selected account is the authority for service location. A
            # table-bound account stays at its table. A tableless account stays
            # an inside-space account even if an old/stale POS form submits
            # "table" without a table (the production bug seen from + طلب).
            if visit.table_id:
                if table is not None and table.pk != visit.table_id:
                    validation_errors.append('الطاولة المحددة لا تطابق طاولة الحساب المفتوح.')
                table = visit.table
                table_id = str(visit.table_id)
                posted_mode = request.POST.get('fulfillment_mode', '').strip()
                if posted_mode and posted_mode != Order.FulfillmentMode.TABLE:
                    validation_errors.append('طريقة الطلب لا تطابق الحساب المرتبط بطاولة.')
                fulfillment_mode = Order.FulfillmentMode.TABLE
            else:
                table = None
                table_id = ''
                fulfillment_mode = Order.FulfillmentMode.INSIDE_SPACE
            fulfillment_error = ''
        else:
            fulfillment_mode, fulfillment_error = _validate_fulfillment_mode(
                request, settings, table=table, allow_table=bool(table)
            )
            if table:
                fulfillment_mode = Order.FulfillmentMode.TABLE
        if fulfillment_error:
            validation_errors.append(fulfillment_error)
        if (
            not visit
            and request.POST.get('fulfillment_mode') == Order.FulfillmentMode.TABLE
            and not table
        ):
            validation_errors.append('يرجى اختيار طاولة لهذا الطلب.')
        if not selected:
            context.update({
                'error': 'يرجى اختيار عنصر واحد على الأقل.',
                'form_values': request.POST,
                'selected_table_id': table_id,
                'selected_visit_id': visit_id,
            })
            return render(request, 'staff/pos.html', context)

        subtotal = _subtotal_for_selected(selected)
        delivery_data, delivery_errors = _validate_delivery_details(
            request, settings, fulfillment_mode, subtotal
        )
        validation_errors.extend(delivery_errors)

        errors = {}
        customer_name = request.POST.get('customer_name', '').strip()
        customer_phone = _validate_phone_input(
            request.POST.get('customer_phone', ''),
            'رقم الهاتف',
            errors,
            required=(
                fulfillment_mode == Order.FulfillmentMode.DELIVERY
                and (settings.require_delivery_phone or settings.require_phone_for_delivery)
            ),
        )
        if errors:
            validation_errors.append(errors['رقم الهاتف'])

        member_id = request.POST.get('member_id', '').strip()
        member = None
        if member_id and member_id.isdigit():
            member = Member.objects.filter(pk=int(member_id)).first()
        if member_id and not member:
            validation_errors.append('العضو المحدد غير صالح.')
        member_context = get_active_member_context(member) if member else None

        if validation_errors:
            context.update({
                'error': ' '.join(validation_errors),
                'form_values': request.POST,
                'selected_table_id': table_id,
                'selected_visit_id': visit_id,
            })
            return render(request, 'staff/pos.html', context)

        recipient_kind = request.POST.get('recipient_kind', Order.RecipientKind.CUSTOMER)
        recipient_note = request.POST.get('recipient_note', '').strip()
        if recipient_kind not in Order.RecipientKind.values:
            validation_errors.append('نوع المستفيد غير صالح.')
        if len(recipient_note) > 120:
            validation_errors.append('اسم المستفيد أطول من الحد المسموح.')
        if validation_errors:
            context.update({
                'error': ' '.join(validation_errors),
                'form_values': request.POST,
                'selected_table_id': table_id,
                'selected_visit_id': visit_id,
            })
            return render(request, 'staff/pos.html', context)
        general_note = request.POST.get('general_note', '').strip()
        service_mode = (
            Order.ServiceMode.TABLE
            if fulfillment_mode == Order.FulfillmentMode.TABLE
            else (
                Order.ServiceMode.TAKEAWAY
                if fulfillment_mode == Order.FulfillmentMode.TAKEAWAY
                else Order.ServiceMode.DINE_IN
            )
        )
        table_label = _order_location_note(table, service_mode, fulfillment_mode)
        note_parts = [
            'Source: staff/pos',
            f'المكان: {table_label}',
            f'الاسم: {customer_name}' if customer_name else '',
            f'الهاتف: {customer_phone}' if customer_phone else '',
            f'العضو: {member.name_ar} / {member.phone}' if member else '',
            general_note,
        ]
        order = _create_order_from_selected_items(
            table,
            selected,
            note_parts,
            status=Order.Status.NEW,
            service_mode=service_mode,
            fulfillment_mode=fulfillment_mode,
            delivery_data=delivery_data,
            member_context=member_context,
            visit=visit,
            entered_by=request.user,
            entry_source=Order.EntrySource.STAFF_POS,
            recipient_kind=recipient_kind,
            recipient_note=recipient_note,
        )
        if visit:
            HubVisit.objects.filter(pk=visit.pk).update(last_activity_at=timezone.now())
            ActivityLog.objects.create(
                actor=request.user,
                action='visit.order_linked',
                details={'visit_id': visit.pk, 'order_id': order.pk, 'source': 'staff_pos'},
            )
        ActivityLog.objects.create(
            actor=request.user,
            action='staff_pos_order_created',
            details={
                'order_public_code': str(order.public_code),
                'table_id': table.id if table else None,
                'fulfillment_mode': fulfillment_mode,
            },
        )
        return redirect('staff_cashier_order', public_code=order.public_code)

    return render(request, 'staff/pos.html', context)