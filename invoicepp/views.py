import json
import re
from decimal import Decimal, InvalidOperation
from datetime import date, datetime
from functools import wraps
from urllib.parse import quote

from django.contrib import messages
from django.contrib.auth.hashers import check_password, make_password
from django.db import connection, transaction, IntegrityError
from django.http import JsonResponse, HttpResponse
from django.shortcuts import render, redirect
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from .invoicepdf import build_invoice_pdf


# ---------------------------------------------------------------- helpers
def fetch_all(sql, params=None):
    with connection.cursor() as cursor:
        cursor.execute(sql, params or [])
        cols = [c[0] for c in cursor.description]
        return [dict(zip(cols, row)) for row in cursor.fetchall()]


def fetch_one(sql, params=None):
    rows = fetch_all(sql, params)
    return rows[0] if rows else None


def parse_date(value):
    value = (value or '').strip()
    if not value:
        return None
    try:
        return datetime.strptime(value, '%d/%m/%Y').date()
    except ValueError:
        return None


def fmt_date(d):
    return d.strftime('%d/%m/%Y') if d else ''


def up(value):
    """Trim and convert to capitals."""
    return (value or '').strip().upper()


def clean_paid(value):
    return 'PAID' if up(value) == 'PAID' else 'UNPAID'


def parse_items(p):
    items = []
    for desc, qty, price in zip(p.getlist('description'),
                                p.getlist('quantity'),
                                p.getlist('price')):
        if not desc.strip():
            continue
        try:
            q, pr = int(float(qty or 1)), Decimal(price or 0)
        except (ValueError, InvalidOperation):
            continue
        items.append((up(desc), q, pr, q * pr))
    return items


def items_to_json(items):
    return json.dumps([
        {'desc': d, 'qty': q, 'price': float(pr), 'amount': float(a)}
        for d, q, pr, a in items
    ])


# ---------------------------------------------------------------- login / logout
USERNAME_RE = re.compile(r'^[A-Za-z0-9._@-]{3,50}$')


def login_required(view):
    """Allow only signed-in, active users (looked up in the manageuser table)."""
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        uid = request.session.get('uid')
        if uid:
            u = fetch_one(
                "SELECT id, username, department, is_admin FROM manageuser "
                "WHERE id = %s AND is_active = 1", [uid])
            if u:
                request.appuser = u
                # keep what the header shows up to date
                request.session['username'] = u['username']
                request.session['department'] = u['department']
                request.session['is_admin'] = bool(u['is_admin'])
                return view(request, *args, **kwargs)
            request.session.flush()          # user was disabled or deleted

        if request.headers.get('x-requested-with') == 'XMLHttpRequest':
            return JsonResponse({'error': 'Login required.'}, status=401)
        return redirect(f"{reverse('login')}?next={quote(request.get_full_path())}")
    return wrapper


def admin_required(view):
    @wraps(view)
    @login_required
    def wrapper(request, *args, **kwargs):
        if not request.appuser['is_admin']:
            return redirect('index')
        return view(request, *args, **kwargs)
    return wrapper


def login_view(request):
    """Home page. Already signed in -> straight to the invoice list."""
    if request.session.get('uid'):
        return redirect('index')

    next_url = request.POST.get('next') or request.GET.get('next') or ''
    ctx = {'next': next_url}

    if request.method == 'POST':
        username = (request.POST.get('username') or '').strip()
        password = request.POST.get('password') or ''
        u = fetch_one(
            "SELECT id, username, password, department, is_admin, is_active "
            "FROM manageuser WHERE username = %s", [username])

        if u and u['is_active'] and check_password(password, u['password']):
            request.session.flush()                      # fresh session on login
            request.session['uid'] = u['id']
            request.session['username'] = u['username']
            request.session['department'] = u['department']
            request.session['is_admin'] = bool(u['is_admin'])
            if next_url and url_has_allowed_host_and_scheme(
                    next_url, allowed_hosts={request.get_host()},
                    require_https=request.is_secure()):
                return redirect(next_url)
            return redirect('index')

        ctx['error'] = 'INVALID USERNAME OR PASSWORD.'
        ctx['username'] = username

    return render(request, 'login.html', ctx)


@require_POST
def logout_view(request):
    request.session.flush()
    return redirect('login')


# ---------------------------------------------------------------- user management (admins)
@admin_required
def users(request):
    rows = fetch_all(
        "SELECT id, username, department, is_admin, is_active, creationdate "
        "FROM manageuser ORDER BY username")
    return render(request, 'users.html', {'rows': rows})


@admin_required
@require_POST
def save_user(request):
    p = request.POST
    uid = (p.get('id') or '').strip()
    username = (p.get('username') or '').strip()
    department = up(p.get('department'))
    password = p.get('password') or ''
    is_admin = 1 if p.get('role') == 'ADMIN' else 0
    is_active = 0 if p.get('status') == 'INACTIVE' else 1

    if not USERNAME_RE.match(username):
        messages.error(request, 'USERNAME: 3-50 LETTERS, NUMBERS OR . _ @ - ONLY.')
        return redirect('users')
    if not department:
        messages.error(request, 'DEPARTMENT IS REQUIRED.')
        return redirect('users')
    if (not uid or password) and len(password) < 6:
        messages.error(request, 'PASSWORD MUST BE AT LEAST 6 CHARACTERS.')
        return redirect('users')

    try:
        if uid:
            uid = int(uid)
            if uid == request.appuser['id']:       # never lock yourself out
                is_admin, is_active = 1, 1
            sql = ("UPDATE manageuser SET username=%s, department=%s, is_admin=%s, is_active=%s")
            args = [username, department, is_admin, is_active]
            if password:
                sql += ", password=%s"
                args.append(make_password(password))
            sql += " WHERE id=%s"
            args.append(uid)
            with connection.cursor() as cursor:
                cursor.execute(sql, args)
            messages.success(request, 'USER UPDATED.')
        else:
            with connection.cursor() as cursor:
                cursor.execute(
                    "INSERT INTO manageuser (username, password, department, is_admin, is_active) "
                    "VALUES (%s,%s,%s,%s,%s)",
                    [username, make_password(password), department, is_admin, is_active])
            messages.success(request, 'USER ADDED.')
    except IntegrityError:
        messages.error(request, 'THAT USERNAME ALREADY EXISTS.')
    return redirect('users')


@admin_required
@require_POST
def delete_user(request, uid):
    if uid == request.appuser['id']:
        messages.error(request, 'YOU CANNOT DELETE YOUR OWN USER.')
    else:
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM manageuser WHERE id = %s", [uid])
        messages.success(request, 'USER DELETED.')
    return redirect('users')


# ---------------------------------------------------------------- numbering
def generate_invoice_id():
    prefix = "INV" + date.today().strftime("%Y%m%d")
    row = fetch_one(
        "SELECT MAX(invoiceid) AS last FROM invoice WHERE invoiceid LIKE %s",
        [prefix + "%"]
    )
    last = row['last'] if row else None
    number = int(last[len(prefix):]) + 1 if last else 1
    return f"{prefix}{number:04d}"


FIRST_INVOICE_NO = 3001      # the first new invoice of each type gets this number


def next_invoice_no(type_id):
    """GST -> 'INV-G 3001', SERVICE -> 'INV-S 3001' (separate sequence per type).
    Numbers start at FIRST_INVOICE_NO, then go up by 1. Older invoices with
    smaller numbers (e.g. INV-G 0004) are left as they are."""
    t = fetch_one("SELECT prefix FROM invoicetype WHERE id = %s", [type_id])
    if not t or not t['prefix']:
        return ''
    prefix = t['prefix']
    row = fetch_one(
        "SELECT MAX(CAST(SUBSTRING(invoiceno, %s) AS UNSIGNED)) AS last "
        "FROM invoice WHERE invoicetypeid = %s AND invoiceno LIKE %s",
        [len(prefix) + 2, type_id, prefix + ' %']
    )
    last = row['last'] if row and row['last'] else 0
    last = max(last, FIRST_INVOICE_NO - 1)     # never go below the start number
    return f"{prefix} {last + 1:04d}"


@login_required
def next_no(request):
    return JsonResponse({'invoice_no': next_invoice_no(request.GET.get('type'))})


# ---------------------------------------------------------------- index
@login_required
def index(request):
    invoice_no = request.GET.get('invoice_no', '').strip()
    sql = """
        SELECT i.invoiceid,
               i.invoiceno AS invoice_number,
               i.invoicedate AS invoice_date,
               i.customername AS customer_name,
               COALESCE(SUM(t.amount), 0) AS amount,
               i.creationdate AS created_at,
               (UPPER(i.paidstatus) = 'PAID') AS is_paid,
               IF(UPPER(i.paidstatus) = 'PAID', 'PAID', 'UNPAID') AS paid_status,
               i.creatorname AS created_by
        FROM invoice i
        LEFT JOIN invoiceitems t ON t.invoiceid = i.invoiceid
    """
    params = []
    if invoice_no:
        sql += " WHERE i.invoiceno = %s"
        params.append(invoice_no)
    sql += " GROUP BY i.invoiceid ORDER BY i.creationdate DESC"
    return render(request, 'index.html', {'invoices': fetch_all(sql, params)})


# ---------------------------------------------------------------- add
@login_required
def add_invoice(request):
    invoice_types = fetch_all("SELECT id, type_name FROM invoicetype ORDER BY type_name")

    if request.method != 'POST':
        return render(request, 'invoice.html', {
            'invoice_types': invoice_types,
            'invoiceid': generate_invoice_id(),
        })

    p = request.POST
    invoice_id = p.get('invoiceid') or generate_invoice_id()
    if fetch_one("SELECT invoiceid FROM invoice WHERE invoiceid = %s", [invoice_id]):
        invoice_id = generate_invoice_id()

    items = parse_items(p)
    if not p.get('invoice_type') or not items or not parse_date(p.get('invoice_date')):
        return render(request, 'invoice.html', {
            'invoice_types': invoice_types,
            'invoiceid': invoice_id,
            'error': 'Select an invoice type, enter a valid invoice date (DD/MM/YYYY) '
                     'and add at least one item.',
        })

    # creator name: what was typed, otherwise the person who is logged in
    creator = up(p.get('creator_name')) or up(request.session.get('username'))

    try:
        with transaction.atomic():           # both tables save, or neither
            with connection.cursor() as cursor:
                # lock the type row so two users can't take the same number
                cursor.execute("SELECT id FROM invoicetype WHERE id = %s FOR UPDATE",
                               [p.get('invoice_type')])
                invoice_no = next_invoice_no(p.get('invoice_type'))   # real number is fixed here

                cursor.execute(
                    "INSERT INTO invoice (invoiceid, invoicetypeid, invoiceno, invoicedate, "
                    "referenceno, duedate, customername, address, fromdate, todate, "
                    "reference, creatorname, paidstatus) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    [invoice_id, p.get('invoice_type'), invoice_no,
                     parse_date(p.get('invoice_date')), up(p.get('reference_no')),
                     parse_date(p.get('due_date')), up(p.get('customer_name')),
                     up(p.get('address')), parse_date(p.get('from_date')),
                     parse_date(p.get('to_date')), up(p.get('reference')),
                     creator, clean_paid(p.get('paid_status'))]
                )
                for sno, (desc, qty, price, amount) in enumerate(items, start=1):
                    cursor.execute(
                        "INSERT INTO invoiceitems (invoiceid, sno, description, qty, unitprice, amount) "
                        "VALUES (%s,%s,%s,%s,%s,%s)",
                        [invoice_id, sno, desc, qty, price, amount]
                    )
    except IntegrityError:
        return render(request, 'invoice.html', {
            'invoice_types': invoice_types,
            'invoiceid': generate_invoice_id(),
            'error': 'Could not save the invoice. Please try again.',
        })

    return redirect('index')


# ---------------------------------------------------------------- edit
def render_edit(request, invoice_types, inv, invoiceid, items_json, error=None):
    for f in ('invoicedate', 'duedate', 'fromdate', 'todate'):
        if not isinstance(inv[f], str):
            inv[f] = fmt_date(inv[f])
    return render(request, 'invoice.html', {
        'invoice_types': invoice_types,
        'inv': inv,
        'invoiceid': invoiceid,
        'items_json': items_json,
        'edit': True,
        'error': error,
    })


@login_required
def edit_invoice(request, invoiceid):
    invoice_types = fetch_all("SELECT id, type_name FROM invoicetype ORDER BY type_name")
    inv = fetch_one("SELECT * FROM invoice WHERE invoiceid = %s", [invoiceid])
    if not inv:
        return redirect('index')

    if request.method == 'POST':
        p = request.POST
        items = parse_items(p)

        if not parse_date(p.get('invoice_date')) or not items:
            return render_edit(request, invoice_types, inv, invoiceid, items_to_json(items),
                               'Enter a valid invoice date (DD/MM/YYYY) and at least one item.')

        with transaction.atomic():
            with connection.cursor() as cursor:
                # invoice type and invoice number are never changed on edit
                cursor.execute(
                    "UPDATE invoice SET invoicedate=%s, referenceno=%s, duedate=%s, "
                    "customername=%s, address=%s, fromdate=%s, todate=%s, "
                    "reference=%s, creatorname=%s, paidstatus=%s WHERE invoiceid=%s",
                    [parse_date(p.get('invoice_date')), up(p.get('reference_no')),
                     parse_date(p.get('due_date')), up(p.get('customer_name')),
                     up(p.get('address')), parse_date(p.get('from_date')),
                     parse_date(p.get('to_date')), up(p.get('reference')),
                     up(p.get('creator_name')), clean_paid(p.get('paid_status')), invoiceid]
                )
                cursor.execute("DELETE FROM invoiceitems WHERE invoiceid = %s", [invoiceid])
                for sno, (desc, q, pr, amt) in enumerate(items, start=1):
                    cursor.execute(
                        "INSERT INTO invoiceitems (invoiceid, sno, description, qty, unitprice, amount) "
                        "VALUES (%s,%s,%s,%s,%s,%s)",
                        [invoiceid, sno, desc, q, pr, amt]
                    )
        return redirect('index')

    rows = fetch_all(
        "SELECT description, qty, unitprice, amount FROM invoiceitems "
        "WHERE invoiceid = %s ORDER BY sno", [invoiceid]
    )
    items_json = json.dumps([
        {'desc': r['description'], 'qty': r['qty'],
         'price': float(r['unitprice']), 'amount': float(r['amount'])}
        for r in rows
    ])
    return render_edit(request, invoice_types, inv, invoiceid, items_json)


# ---------------------------------------------------------------- download (PDF)
@login_required
def download_invoice(request, invoiceid):
    # join invoicetype so the PDF knows if this is a GST or a SERVICE invoice
    inv = fetch_one(
        "SELECT i.*, t.type_name AS invoicetype, t.prefix AS invoiceprefix "
        "FROM invoice i LEFT JOIN invoicetype t ON t.id = i.invoicetypeid "
        "WHERE i.invoiceid = %s", [invoiceid]
    )
    if not inv:
        return redirect('index')

    items = fetch_all(
        "SELECT description, qty, unitprice, amount FROM invoiceitems "
        "WHERE invoiceid = %s ORDER BY sno", [invoiceid]
    )
    pdf = build_invoice_pdf(inv, items)

    filename = (inv['invoiceno'] or invoiceid).replace(' ', '_') + '.pdf'
    response = HttpResponse(pdf, content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


# ---------------------------------------------------------------- delete
@login_required
def delete_invoice(request, invoiceid):
    if request.method != 'POST':
        return redirect('index')
    with connection.cursor() as cursor:      # items are removed by ON DELETE CASCADE
        cursor.execute("DELETE FROM invoice WHERE invoiceid = %s", [invoiceid])
    return redirect('index')


# ---------------------------------------------------------------- customers
@login_required
def customer_list(request):
    rows = fetch_all("SELECT id, customername, address FROM customer ORDER BY customername")
    return JsonResponse({'customer': rows})


@login_required
def add_customer(request):
    if request.method != 'POST':
        return JsonResponse({'error': 'POST only'}, status=405)

    name = up(request.POST.get('customername'))
    address = up(request.POST.get('address'))
    if not name or not address:
        return JsonResponse({'error': 'Name and address are required.'}, status=400)

    existing = fetch_one(
        "SELECT id FROM customer WHERE customername = %s AND address = %s", [name, address]
    )
    if existing:
        return JsonResponse({'id': existing['id'], 'customername': name, 'address': address})

    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO customer (customername, address) VALUES (%s, %s)",
            [name, address]
        )
        new_id = cursor.lastrowid

    return JsonResponse({'id': new_id, 'customername': name, 'address': address})