import os
import secrets
from collections import defaultdict
from datetime import datetime, timedelta
from functools import wraps
from zoneinfo import ZoneInfo

from flask import (Flask, abort, flash, redirect, render_template, request,
                   session, url_for)
from flask_login import (LoginManager, UserMixin, current_user, login_required,
                         login_user, logout_user)
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import func, inspect
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "dev-secret-change-me")

db_url = os.environ.get("DATABASE_URL", "sqlite:///chicken.db")
if db_url.startswith("postgresql://"):
    db_url = db_url.replace("postgresql://", "postgresql+psycopg2://", 1)
app.config["SQLALCHEMY_DATABASE_URI"] = db_url
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {"pool_pre_ping": True}

TZ = ZoneInfo(os.environ.get("TIMEZONE", "Asia/Manila"))

db = SQLAlchemy(app)
login_manager = LoginManager(app)
login_manager.login_view = "login"

CATEGORIES = ["Whole chicken", "Chicken parts", "Adidas (feet)",
              "Laman loob (giblets)", "Other"]
UNITS = ["kg", "pcs", "pack"]
IN_REASONS = ["From plant", "Bought from supplier", "Returned by customer", "Adjustment"]
OUT_REASONS = ["Spoilage / expired", "Trimming loss", "Own use", "Adjustment"]
WASTE_REASONS = ("Spoilage / expired", "Trimming loss")
SALE_ROWS = 6
STOCK_ROWS = 6

DEFAULT_TRUCKS = ["Truck 1", "Truck 2"]
DEFAULT_PRODUCTS = [
    ("Whole chicken - FCB", "Whole chicken", "kg"),
    ("Whole chicken - FCC", "Whole chicken", "kg"),
    ("Whole chicken - Good", "Whole chicken", "kg"),
    ("Breast", "Chicken parts", "kg"),
    ("Thigh", "Chicken parts", "kg"),
    ("Drumstick", "Chicken parts", "kg"),
    ("Wings", "Chicken parts", "kg"),
    ("Leeg (neck)", "Chicken parts", "kg"),
    ("Ulo (head)", "Chicken parts", "kg"),
    ("Adidas (feet)", "Adidas (feet)", "kg"),
    ("Atay (liver)", "Laman loob (giblets)", "kg"),
    ("Balun (gizzard)", "Laman loob (giblets)", "kg"),
    ("Puso (heart)", "Laman loob (giblets)", "kg"),
    ("Isaw (intestines)", "Laman loob (giblets)", "kg"),
]


# ----------------------------------------------------------------- models
class Truck(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), unique=True, nullable=False)


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="staff")
    truck_id = db.Column(db.Integer, db.ForeignKey("truck.id"))
    truck = db.relationship("Truck")

    @property
    def is_admin(self):
        return self.role == "admin"


class Product(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), unique=True, nullable=False)
    category = db.Column(db.String(40), nullable=False, default="Other")
    unit = db.Column(db.String(10), nullable=False, default="kg")
    reorder_level = db.Column(db.Float, nullable=False, default=0)  # compared with total stock
    price = db.Column(db.Float, nullable=False, default=0)          # selling price per unit
    avg_cost = db.Column(db.Float, nullable=False, default=0)       # moving average cost per unit
    levels = db.relationship("StockLevel", backref="product", cascade="all, delete-orphan")
    movements = db.relationship("Movement", backref="product", cascade="all, delete-orphan")

    @property
    def stock(self):
        return sum(l.qty for l in self.levels)

    def stock_on(self, truck_id):
        for l in self.levels:
            if l.truck_id == truck_id:
                return l.qty
        return 0.0

    @property
    def is_low(self):
        return self.stock <= self.reorder_level

    @property
    def value(self):
        return self.stock * self.avg_cost


class StockLevel(db.Model):
    """How much of a product is on a given truck."""
    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey("product.id"), nullable=False)
    truck_id = db.Column(db.Integer, db.ForeignKey("truck.id"), nullable=False)
    qty = db.Column(db.Float, nullable=False, default=0)
    truck = db.relationship("Truck")
    __table_args__ = (db.UniqueConstraint("product_id", "truck_id"),)


class Customer(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), unique=True, nullable=False)
    phone = db.Column(db.String(40))
    address = db.Column(db.String(255))
    notes = db.Column(db.String(255))


class Movement(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey("product.id"), nullable=False)
    truck_id = db.Column(db.Integer, db.ForeignKey("truck.id"), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    kind = db.Column(db.String(5), nullable=False)  # in | out
    reason = db.Column(db.String(40), nullable=False)
    qty = db.Column(db.Float, nullable=False)
    unit_cost = db.Column(db.Float, nullable=False, default=0)
    date = db.Column(db.Date, nullable=False)
    notes = db.Column(db.String(255))
    sale_id = db.Column(db.Integer, db.ForeignKey("sale.id"))
    truck = db.relationship("Truck")
    user = db.relationship("User")

    @property
    def cost(self):
        return self.qty * self.unit_cost

    @property
    def is_transfer(self):
        return self.reason in ("Transfer in", "Transfer out")


class Sale(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    date = db.Column(db.Date, nullable=False)
    customer_id = db.Column(db.Integer, db.ForeignKey("customer.id"))
    truck_id = db.Column(db.Integer, db.ForeignKey("truck.id"), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    notes = db.Column(db.String(255))
    customer = db.relationship("Customer")
    truck = db.relationship("Truck")
    user = db.relationship("User")
    items = db.relationship("SaleItem", backref="sale", cascade="all, delete-orphan")

    @property
    def total(self):
        return sum(i.total for i in self.items)

    @property
    def profit(self):
        return sum(i.profit for i in self.items)


class SaleItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    sale_id = db.Column(db.Integer, db.ForeignKey("sale.id"), nullable=False)
    product_id = db.Column(db.Integer, db.ForeignKey("product.id"), nullable=False)
    qty = db.Column(db.Float, nullable=False)
    unit_price = db.Column(db.Float, nullable=False)
    unit_cost = db.Column(db.Float, nullable=False, default=0)
    product = db.relationship("Product")

    @property
    def total(self):
        return self.qty * self.unit_price

    @property
    def profit(self):
        return self.qty * (self.unit_price - self.unit_cost)


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


# ---------------------------------------------------------------- helpers
def today():
    return datetime.now(TZ).date()


def pdate(value):
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return today()


def num(value, default=0.0):
    try:
        return float(value)
    except (ValueError, TypeError):
        return default


def admin_required(fn):
    @wraps(fn)
    @login_required
    def wrapper(*args, **kwargs):
        if not current_user.is_admin:
            flash("Admin access only.", "error")
            return redirect(url_for("dashboard"))
        return fn(*args, **kwargs)
    return wrapper


def csrf_token():
    if "_csrf" not in session:
        session["_csrf"] = secrets.token_hex(16)
    return session["_csrf"]


@app.before_request
def csrf_protect():
    if request.method == "POST":
        sent = request.form.get("_csrf", "")
        if not sent or not secrets.compare_digest(sent, session.get("_csrf", "")):
            abort(400, "Invalid or missing form token. Refresh the page and try again.")


@app.template_filter("peso")
def peso(value):
    return "₱{:,.2f}".format(value or 0)


@app.template_filter("qty")
def qty_fmt(value):
    text = "{:,.3f}".format(value or 0).rstrip("0").rstrip(".")
    return text or "0"


def all_trucks():
    return Truck.query.order_by(Truck.name).all()


app.jinja_env.globals.update(csrf_token=csrf_token, today=today,
                             CATEGORIES=CATEGORIES, UNITS=UNITS,
                             IN_REASONS=IN_REASONS, OUT_REASONS=OUT_REASONS)


def resolve_truck(raw):
    """Admins pick a truck in the form. Staff always work on their own truck."""
    if current_user.is_admin:
        return db.session.get(Truck, int(num(raw))) if raw else None
    return current_user.truck


def no_truck_error():
    flash("Choose a truck." if current_user.is_admin
          else "You're not assigned to a truck yet. Ask the admin.", "error")


def change_stock(product, truck_id, delta):
    for level in product.levels:
        if level.truck_id == truck_id:
            level.qty = round(max(level.qty + delta, 0), 3)
            return
    product.levels.append(StockLevel(truck_id=truck_id, qty=round(max(delta, 0), 3)))


def sales_sum(*conditions):
    q = db.session.query(
        func.coalesce(func.sum(SaleItem.qty * SaleItem.unit_price), 0),
        func.coalesce(func.sum(SaleItem.qty * (SaleItem.unit_price - SaleItem.unit_cost)), 0),
    ).join(Sale, Sale.id == SaleItem.sale_id)
    for c in conditions:
        q = q.filter(c)
    revenue, profit = q.one()
    return float(revenue), float(profit)


def week_chart(*conditions):
    t = today()
    week = []
    for i in range(6, -1, -1):
        d = t - timedelta(days=i)
        revenue, _ = sales_sum(Sale.date == d, *conditions)
        week.append({"date": d, "amount": revenue})
    peak = max([w["amount"] for w in week] + [1])
    for w in week:
        w["pct"] = round(w["amount"] / peak * 100)
    return week


# ------------------------------------------------------------------- auth
@app.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        user = User.query.filter_by(username=request.form.get("username", "").strip()).first()
        if user and check_password_hash(user.password_hash, request.form.get("password", "")):
            login_user(user)
            return redirect(url_for("dashboard"))
        flash("Wrong username or password.", "error")
    return render_template("login.html")


@app.route("/logout", methods=["POST"])
@login_required
def logout():
    logout_user()
    return redirect(url_for("login"))


@app.route("/account", methods=["GET", "POST"])
@login_required
def account():
    if request.method == "POST":
        current = request.form.get("current", "")
        new = request.form.get("new", "")
        if not check_password_hash(current_user.password_hash, current):
            flash("Current password is wrong.", "error")
        elif len(new) < 8:
            flash("New password must be at least 8 characters.", "error")
        else:
            current_user.password_hash = generate_password_hash(new)
            db.session.commit()
            flash("Password changed.", "success")
        return redirect(url_for("account"))
    return render_template("account.html")


# -------------------------------------------------------------- dashboard
@app.route("/")
@login_required
def dashboard():
    t = today()
    month_start = t.replace(day=1)

    if not current_user.is_admin:
        mine = Sale.user_id == current_user.id
        my_today, _ = sales_sum(Sale.date == t, mine)
        my_month, _ = sales_sum(Sale.date >= month_start, mine)
        truck = current_user.truck
        on_truck = []
        if truck:
            for p in Product.query.order_by(Product.category, Product.name):
                q = p.stock_on(truck.id)
                if q > 0:
                    on_truck.append((p, q))
        return render_template(
            "dashboard.html",
            my_today=my_today, my_month=my_month, truck=truck, on_truck=on_truck,
            week=week_chart(mine),
            recent_sales=Sale.query.filter_by(user_id=current_user.id)
                .order_by(Sale.date.desc(), Sale.id.desc()).limit(5).all(),
        )

    products = Product.query.order_by(Product.name).all()
    today_sales, _ = sales_sum(Sale.date == t)
    month_sales, month_profit = sales_sum(Sale.date >= month_start)
    waste_cost = sum(m.cost for m in Movement.query.filter(
        Movement.kind == "out", Movement.reason.in_(WASTE_REASONS),
        Movement.date >= month_start))

    top = db.session.query(
        Product.name, Product.unit,
        func.sum(SaleItem.qty), func.sum(SaleItem.qty * SaleItem.unit_price),
    ).join(SaleItem, SaleItem.product_id == Product.id) \
     .join(Sale, Sale.id == SaleItem.sale_id) \
     .filter(Sale.date >= month_start) \
     .group_by(Product.id, Product.name, Product.unit) \
     .order_by(func.sum(SaleItem.qty * SaleItem.unit_price).desc()).limit(5).all()

    staff_rows = []
    for u in User.query.order_by(User.username):
        d_rev, _ = sales_sum(Sale.date == t, Sale.user_id == u.id)
        m_rev, m_profit = sales_sum(Sale.date >= month_start, Sale.user_id == u.id)
        staff_rows.append({"user": u, "today": d_rev, "month": m_rev, "profit": m_profit})

    truck_rows = []
    for tr in all_trucks():
        d_rev, _ = sales_sum(Sale.date == t, Sale.truck_id == tr.id)
        m_rev, _ = sales_sum(Sale.date >= month_start, Sale.truck_id == tr.id)
        value = sum(l.qty * l.product.avg_cost for l in StockLevel.query.filter_by(truck_id=tr.id))
        truck_rows.append({"truck": tr, "today": d_rev, "month": m_rev, "value": value})

    return render_template(
        "dashboard.html",
        product_count=len(products),
        stock_value=sum(p.value for p in products),
        today_sales=today_sales, month_sales=month_sales, month_profit=month_profit,
        waste_cost=waste_cost, week=week_chart(), top=top,
        staff_rows=staff_rows, truck_rows=truck_rows,
        low=[p for p in products if p.is_low],
        recent_sales=Sale.query.order_by(Sale.date.desc(), Sale.id.desc()).limit(5).all(),
    )


# --------------------------------------------------------------- products
@app.route("/products", methods=["GET", "POST"])
@login_required
def products():
    if request.method == "POST":
        if not current_user.is_admin:
            abort(403)
        name = request.form.get("name", "").strip()
        category = request.form.get("category")
        unit = request.form.get("unit")
        if not name:
            flash("Product name is required.", "error")
        elif category not in CATEGORIES or unit not in UNITS:
            flash("Pick a valid category and unit.", "error")
        elif Product.query.filter(func.lower(Product.name) == name.lower()).first():
            flash("That product already exists.", "error")
        else:
            db.session.add(Product(
                name=name, category=category, unit=unit,
                price=max(num(request.form.get("price")), 0),
                reorder_level=max(num(request.form.get("reorder_level")), 0)))
            db.session.commit()
            flash("Product added.", "success")
        return redirect(url_for("products"))

    items = Product.query.order_by(Product.category, Product.name).all()
    trucks = all_trucks()
    if not current_user.is_admin:
        trucks = [current_user.truck] if current_user.truck else []
    return render_template("products.html", items=items, trucks=trucks,
                           all_trucks=all_trucks(),
                           total_value=sum(p.value for p in items))


@app.route("/products/<int:product_id>/edit", methods=["POST"])
@admin_required
def product_edit(product_id):
    p = db.get_or_404(Product, product_id)
    name = request.form.get("name", "").strip()
    category = request.form.get("category")
    clash = Product.query.filter(func.lower(Product.name) == name.lower(),
                                 Product.id != p.id).first() if name else None
    if not name or category not in CATEGORIES:
        flash("Name and category are required.", "error")
    elif clash:
        flash("Another product already has that name.", "error")
    else:
        p.name, p.category = name, category
        p.price = max(num(request.form.get("price"), p.price), 0)
        p.reorder_level = max(num(request.form.get("reorder_level"), p.reorder_level), 0)
        db.session.commit()
        flash("Product updated.", "success")
    return redirect(url_for("products"))


@app.route("/products/<int:product_id>/remove", methods=["POST"])
@login_required
def product_remove(product_id):
    p = db.get_or_404(Product, product_id)
    truck = resolve_truck(request.form.get("truck_id"))
    reason = request.form.get("reason")
    qty = num(request.form.get("qty"))
    if not truck:
        no_truck_error()
    elif reason not in OUT_REASONS or qty <= 0:
        flash("Enter a quantity above 0.", "error")
    elif qty > p.stock_on(truck.id) + 1e-9:
        flash(f"Only {qty_fmt(p.stock_on(truck.id))} {p.unit} of {p.name} on {truck.name}.", "error")
    else:
        change_stock(p, truck.id, -qty)
        db.session.add(Movement(product_id=p.id, truck_id=truck.id, user_id=current_user.id,
                                kind="out", reason=reason, qty=qty, unit_cost=p.avg_cost,
                                date=pdate(request.form.get("date")),
                                notes=request.form.get("notes", "").strip()))
        db.session.commit()
        flash("Stock removed.", "success")
    return redirect(url_for("products"))


@app.route("/products/<int:product_id>/delete", methods=["POST"])
@admin_required
def product_delete(product_id):
    p = db.get_or_404(Product, product_id)
    if SaleItem.query.filter_by(product_id=p.id).first():
        flash("This product has sales history, so it can't be deleted.", "error")
    else:
        db.session.delete(p)
        db.session.commit()
        flash("Product deleted.", "success")
    return redirect(url_for("products"))


# ------------------------------------------------------------------ stock
@app.route("/stock", methods=["GET", "POST"])
@login_required
def stock():
    if request.method == "POST":
        truck = resolve_truck(request.form.get("truck_id"))
        reason = request.form.get("reason")
        when = pdate(request.form.get("date"))
        notes = request.form.get("notes", "").strip()
        lines = []
        for pid, q, c in zip(request.form.getlist("product_id"),
                             request.form.getlist("qty"),
                             request.form.getlist("total_cost")):
            product = db.session.get(Product, int(num(pid))) if pid else None
            qty = num(q)
            if product and qty > 0:
                lines.append((product, qty, max(num(c), 0)))
        if not truck:
            no_truck_error()
        elif reason not in IN_REASONS:
            flash("Pick where the stock came from.", "error")
        elif not lines:
            flash("Add at least one product with a quantity.", "error")
        else:
            for product, qty, total_cost in lines:
                if total_cost > 0:
                    product.avg_cost = (product.stock * product.avg_cost + total_cost) \
                        / (product.stock + qty)
                    unit_cost = total_cost / qty
                else:
                    unit_cost = product.avg_cost
                change_stock(product, truck.id, qty)
                db.session.add(Movement(product_id=product.id, truck_id=truck.id,
                                        user_id=current_user.id, kind="in", reason=reason,
                                        qty=qty, unit_cost=unit_cost, date=when, notes=notes))
            db.session.commit()
            flash(f"Added {len(lines)} product{'s' if len(lines) != 1 else ''} to {truck.name}.", "success")
        return redirect(url_for("stock"))

    q = Movement.query
    f_truck = None
    if current_user.is_admin:
        f_truck = int(num(request.args.get("truck"))) or None
        if f_truck:
            q = q.filter(Movement.truck_id == f_truck)
    else:
        q = q.filter(Movement.truck_id == (current_user.truck_id or 0))
    return render_template(
        "stock.html",
        products=Product.query.order_by(Product.name).all(),
        trucks=all_trucks(),
        movements=q.order_by(Movement.date.desc(), Movement.id.desc()).limit(100).all(),
        rows=range(STOCK_ROWS), f_truck=f_truck,
    )


@app.route("/stock/transfer", methods=["POST"])
@login_required
def stock_transfer():
    src = resolve_truck(request.form.get("from_truck"))
    dst = db.session.get(Truck, int(num(request.form.get("to_truck"))))
    when = pdate(request.form.get("date"))
    notes = request.form.get("notes", "").strip()
    lines = []
    for pid, q in zip(request.form.getlist("product_id"), request.form.getlist("qty")):
        product = db.session.get(Product, int(num(pid))) if pid else None
        qty = num(q)
        if product and qty > 0:
            lines.append((product, qty))

    wanted = defaultdict(float)
    for product, qty in lines:
        wanted[product.id] += qty
    error = None
    if not src:
        no_truck_error()
        return redirect(url_for("stock"))
    if not dst or dst.id == src.id:
        error = "Choose a different truck to transfer to."
    elif not lines:
        error = "Add at least one product with a quantity."
    else:
        for product, _ in lines:
            if wanted[product.id] > product.stock_on(src.id) + 1e-9:
                error = (f"Not enough {product.name} on {src.name}: only "
                         f"{qty_fmt(product.stock_on(src.id))} {product.unit}.")
                break
    if error:
        flash(error, "error")
        return redirect(url_for("stock"))

    for product, qty in lines:
        change_stock(product, src.id, -qty)
        change_stock(product, dst.id, qty)
        db.session.add(Movement(product_id=product.id, truck_id=src.id, user_id=current_user.id,
                                kind="out", reason="Transfer out", qty=qty,
                                unit_cost=product.avg_cost, date=when,
                                notes=f"To {dst.name}" + (f" - {notes}" if notes else "")))
        db.session.add(Movement(product_id=product.id, truck_id=dst.id, user_id=current_user.id,
                                kind="in", reason="Transfer in", qty=qty,
                                unit_cost=product.avg_cost, date=when,
                                notes=f"From {src.name}" + (f" - {notes}" if notes else "")))
    db.session.commit()
    flash(f"Moved {len(lines)} product{'s' if len(lines) != 1 else ''} from {src.name} to {dst.name}.", "success")
    return redirect(url_for("stock"))


@app.route("/stock/<int:movement_id>/delete", methods=["POST"])
@admin_required
def movement_delete(movement_id):
    m = db.get_or_404(Movement, movement_id)
    if m.sale_id:
        flash("This came from a sale. Delete the sale instead.", "error")
    elif m.is_transfer:
        flash("Transfers can't be deleted. Transfer the stock back instead.", "error")
    elif m.kind == "in" and m.qty > m.product.stock_on(m.truck_id) + 1e-9:
        flash("Can't delete: it would make the stock on that truck negative.", "error")
    else:
        change_stock(m.product, m.truck_id, -m.qty if m.kind == "in" else m.qty)
        db.session.delete(m)
        db.session.commit()
        flash("Entry deleted and stock reversed.", "success")
    return redirect(url_for("stock"))


# -------------------------------------------------------------- customers
@app.route("/customers", methods=["GET", "POST"])
@login_required
def customers():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        if not name:
            flash("Customer name is required.", "error")
        elif Customer.query.filter(func.lower(Customer.name) == name.lower()).first():
            flash("That customer already exists.", "error")
        else:
            db.session.add(Customer(name=name,
                                    phone=request.form.get("phone", "").strip(),
                                    address=request.form.get("address", "").strip()))
            db.session.commit()
            flash("Customer added.", "success")
        return redirect(url_for("customers"))

    stats = {}
    for cid, n, total, last in db.session.query(
            Sale.customer_id, func.count(func.distinct(Sale.id)),
            func.sum(SaleItem.qty * SaleItem.unit_price), func.max(Sale.date)) \
            .join(SaleItem, SaleItem.sale_id == Sale.id) \
            .filter(Sale.customer_id.isnot(None)).group_by(Sale.customer_id):
        stats[cid] = (n, total or 0, last)
    return render_template("customers.html",
                           customers=Customer.query.order_by(Customer.name).all(), stats=stats)


@app.route("/customers/<int:customer_id>")
@login_required
def customer_detail(customer_id):
    c = db.get_or_404(Customer, customer_id)
    sales_list = Sale.query.filter_by(customer_id=c.id) \
        .order_by(Sale.date.desc(), Sale.id.desc()).all()
    usual = db.session.query(
        Product.name, Product.unit, func.sum(SaleItem.qty),
        func.sum(SaleItem.qty * SaleItem.unit_price),
    ).join(SaleItem, SaleItem.product_id == Product.id) \
     .join(Sale, Sale.id == SaleItem.sale_id).filter(Sale.customer_id == c.id) \
     .group_by(Product.id, Product.name, Product.unit) \
     .order_by(func.sum(SaleItem.qty * SaleItem.unit_price).desc()).all()
    return render_template("customer.html", c=c, sales=sales_list, usual=usual,
                           total=sum(s.total for s in sales_list))


@app.route("/customers/<int:customer_id>/edit", methods=["POST"])
@login_required
def customer_edit(customer_id):
    c = db.get_or_404(Customer, customer_id)
    name = request.form.get("name", "").strip()
    clash = Customer.query.filter(func.lower(Customer.name) == name.lower(),
                                  Customer.id != c.id).first() if name else None
    if not name:
        flash("Customer name is required.", "error")
    elif clash:
        flash("Another customer already has that name.", "error")
    else:
        c.name = name
        c.phone = request.form.get("phone", "").strip()
        c.address = request.form.get("address", "").strip()
        c.notes = request.form.get("notes", "").strip()
        db.session.commit()
        flash("Customer updated.", "success")
    return redirect(url_for("customer_detail", customer_id=c.id))


@app.route("/customers/<int:customer_id>/delete", methods=["POST"])
@admin_required
def customer_delete(customer_id):
    c = db.get_or_404(Customer, customer_id)
    if Sale.query.filter_by(customer_id=c.id).first():
        flash("This customer has purchases, so they can't be deleted.", "error")
        return redirect(url_for("customer_detail", customer_id=c.id))
    db.session.delete(c)
    db.session.commit()
    flash("Customer deleted.", "success")
    return redirect(url_for("customers"))


# ------------------------------------------------------------------ sales
@app.route("/sales", methods=["GET", "POST"])
@login_required
def sales():
    if request.method == "POST":
        truck = resolve_truck(request.form.get("truck_id"))
        lines = []
        for pid, q, pr in zip(request.form.getlist("product_id"),
                              request.form.getlist("qty"),
                              request.form.getlist("unit_price")):
            product = db.session.get(Product, int(num(pid))) if pid else None
            qty = num(q)
            if product and qty > 0:
                lines.append((product, qty, max(num(pr, product.price), 0)))

        error = None
        if not truck:
            no_truck_error()
            return redirect(url_for("sales"))
        wanted = defaultdict(float)
        for product, qty, _ in lines:
            wanted[product.id] += qty
        if not lines:
            error = "Add at least one product with a quantity."
        else:
            for product, _, _ in lines:
                if wanted[product.id] > product.stock_on(truck.id) + 1e-9:
                    error = (f"Not enough {product.name} on {truck.name}: only "
                             f"{qty_fmt(product.stock_on(truck.id))} {product.unit}.")
                    break
        if error:
            flash(error, "error")
            return redirect(url_for("sales"))

        customer = None
        new_name = request.form.get("new_customer", "").strip()
        if new_name:
            customer = Customer.query.filter(func.lower(Customer.name) == new_name.lower()).first()
            if not customer:
                customer = Customer(name=new_name)
                db.session.add(customer)
                db.session.flush()
        elif request.form.get("customer_id"):
            customer = db.session.get(Customer, int(num(request.form.get("customer_id"))))

        sale = Sale(date=pdate(request.form.get("date")),
                    customer_id=customer.id if customer else None,
                    truck_id=truck.id, user_id=current_user.id,
                    notes=request.form.get("notes", "").strip())
        db.session.add(sale)
        db.session.flush()
        for product, qty, price in lines:
            db.session.add(SaleItem(sale_id=sale.id, product_id=product.id, qty=qty,
                                    unit_price=price, unit_cost=product.avg_cost))
            db.session.add(Movement(product_id=product.id, truck_id=truck.id,
                                    user_id=current_user.id, kind="out", reason="Sale",
                                    qty=qty, unit_cost=product.avg_cost, date=sale.date,
                                    sale_id=sale.id))
            change_stock(product, truck.id, -qty)
        db.session.commit()
        flash(f"Sale recorded: {peso(sale.total)}.", "success")
        return redirect(url_for("sales"))

    conds = []
    f_truck = f_staff = None
    if current_user.is_admin:
        f_truck = int(num(request.args.get("truck"))) or None
        f_staff = int(num(request.args.get("staff"))) or None
        if f_truck:
            conds.append(Sale.truck_id == f_truck)
        if f_staff:
            conds.append(Sale.user_id == f_staff)
    else:
        conds.append(Sale.user_id == current_user.id)
    q = Sale.query
    for c in conds:
        q = q.filter(c)
    t = today()
    day_total, _ = sales_sum(Sale.date == t, *conds)
    month_total, month_profit = sales_sum(Sale.date >= t.replace(day=1), *conds)
    return render_template(
        "sales.html",
        products=Product.query.order_by(Product.name).all(),
        customers=Customer.query.order_by(Customer.name).all(),
        trucks=all_trucks(), staff=User.query.order_by(User.username).all(),
        records=q.order_by(Sale.date.desc(), Sale.id.desc()).limit(100).all(),
        day_total=day_total, month_total=month_total, month_profit=month_profit,
        rows=range(SALE_ROWS), f_truck=f_truck, f_staff=f_staff,
    )


@app.route("/sales/<int:sale_id>/delete", methods=["POST"])
@admin_required
def sale_delete(sale_id):
    sale = db.get_or_404(Sale, sale_id)
    for item in sale.items:
        change_stock(item.product, sale.truck_id, item.qty)
    Movement.query.filter_by(sale_id=sale.id).delete()
    db.session.delete(sale)
    db.session.commit()
    flash("Sale deleted and stock restored to the truck.", "success")
    return redirect(url_for("sales"))


@app.route("/timbangan")
@login_required
def timbangan():
    return render_template("timbangan.html")


# ---------------------------------------------------------------- reports
@app.route("/reports")
@admin_required
def reports():
    t = today()
    start = pdate(request.args.get("start")) if request.args.get("start") else t.replace(day=1)
    end = pdate(request.args.get("end")) if request.args.get("end") else t

    def grouped(*cols, limit=None):
        revenue = func.sum(SaleItem.qty * SaleItem.unit_price)
        q = db.session.query(
            *cols, func.count(func.distinct(Sale.id)), func.coalesce(revenue, 0),
            func.coalesce(func.sum(SaleItem.qty * (SaleItem.unit_price - SaleItem.unit_cost)), 0),
        ).join(SaleItem, SaleItem.sale_id == Sale.id) \
         .filter(Sale.date >= start, Sale.date <= end) \
         .group_by(*cols).order_by(revenue.desc())
        return q.limit(limit).all() if limit else q.all()

    users_by_id = {u.id: u for u in User.query}
    trucks_by_id = {tr.id: tr for tr in Truck.query}
    customers_by_id = {c.id: c for c in Customer.query}
    return render_template(
        "reports.html", start=start, end=end,
        by_staff=[(users_by_id.get(u), trucks_by_id.get(tr), n, rev, prof)
                  for u, tr, n, rev, prof in grouped(Sale.user_id, Sale.truck_id)],
        by_truck=[(trucks_by_id.get(tr), n, rev, prof) for tr, n, rev, prof in grouped(Sale.truck_id)],
        by_customer=[(customers_by_id.get(c), n, rev, prof)
                     for c, n, rev, prof in grouped(Sale.customer_id, limit=10)],
        total=sales_sum(Sale.date >= start, Sale.date <= end),
    )


# ----------------------------------------------------------- users/trucks
@app.route("/users", methods=["GET", "POST"])
@admin_required
def users():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        role = "admin" if request.form.get("role") == "admin" else "staff"
        truck = db.session.get(Truck, int(num(request.form.get("truck_id")))) \
            if request.form.get("truck_id") else None
        if not username or len(password) < 8:
            flash("Username required and password must be at least 8 characters.", "error")
        elif User.query.filter_by(username=username).first():
            flash("Username already taken.", "error")
        elif role == "staff" and not truck:
            flash("Pick the truck this staff member is assigned to.", "error")
        else:
            db.session.add(User(username=username, role=role,
                                truck_id=truck.id if (truck and role == "staff") else None,
                                password_hash=generate_password_hash(password)))
            db.session.commit()
            flash("User created.", "success")
        return redirect(url_for("users"))
    return render_template("users.html", users=User.query.order_by(User.username).all(),
                           trucks=all_trucks())


@app.route("/users/<int:user_id>/truck", methods=["POST"])
@admin_required
def user_truck(user_id):
    user = db.get_or_404(User, user_id)
    truck = db.session.get(Truck, int(num(request.form.get("truck_id"))))
    if user.is_admin or not truck:
        flash("Only staff can be assigned to a truck.", "error")
    else:
        user.truck_id = truck.id
        db.session.commit()
        flash(f"{user.username} is now on {truck.name}.", "success")
    return redirect(url_for("users"))


@app.route("/users/<int:user_id>/delete", methods=["POST"])
@admin_required
def user_delete(user_id):
    user = db.get_or_404(User, user_id)
    if user.id == current_user.id:
        flash("You can't delete your own account.", "error")
    elif Sale.query.filter_by(user_id=user.id).first() or \
            Movement.query.filter_by(user_id=user.id).first():
        flash("This user has recorded sales or stock, so they can't be deleted. "
              "Change their password instead.", "error")
    else:
        db.session.delete(user)
        db.session.commit()
        flash("User deleted.", "success")
    return redirect(url_for("users"))


@app.route("/trucks", methods=["POST"])
@admin_required
def truck_add():
    name = request.form.get("name", "").strip()
    if not name:
        flash("Truck name is required.", "error")
    elif Truck.query.filter(func.lower(Truck.name) == name.lower()).first():
        flash("That truck already exists.", "error")
    else:
        db.session.add(Truck(name=name))
        db.session.commit()
        flash("Truck added.", "success")
    return redirect(url_for("users"))


@app.route("/trucks/<int:truck_id>/rename", methods=["POST"])
@admin_required
def truck_rename(truck_id):
    truck = db.get_or_404(Truck, truck_id)
    name = request.form.get("name", "").strip()
    clash = Truck.query.filter(func.lower(Truck.name) == name.lower(),
                               Truck.id != truck.id).first() if name else None
    if not name:
        flash("Truck name is required.", "error")
    elif clash:
        flash("Another truck already has that name.", "error")
    else:
        truck.name = name
        db.session.commit()
        flash("Truck renamed.", "success")
    return redirect(url_for("users"))


# --------------------------------------------------------------- bootstrap
def init_db():
    with app.app_context():
        insp = inspect(db.engine)
        if insp.has_table("sale") and "truck_id" not in {c["name"] for c in insp.get_columns("sale")}:
            raise RuntimeError(
                "This database was created by an older version of the app. "
                "Create a new empty database (or drop its tables) and redeploy.")
        db.create_all()
        if User.query.count() == 0:
            username = os.environ.get("ADMIN_USERNAME", "admin")
            password = os.environ.get("ADMIN_PASSWORD", "admin12345")
            db.session.add(User(username=username, role="admin",
                                password_hash=generate_password_hash(password)))
            for name in DEFAULT_TRUCKS:
                db.session.add(Truck(name=name))
            for name, category, unit in DEFAULT_PRODUCTS:
                db.session.add(Product(name=name, category=category, unit=unit))
            db.session.commit()

        # Emergency reset: set RESET_ADMIN_PASSWORD=1 and ADMIN_PASSWORD=<new password> on Render
        if os.environ.get("RESET_ADMIN_PASSWORD") == "1":
            username = os.environ.get("ADMIN_USERNAME", "admin")
            password = os.environ.get("ADMIN_PASSWORD", "")
            if len(password) >= 8:
                user = User.query.filter_by(username=username).first()
                if user:
                    user.password_hash = generate_password_hash(password)
                    user.role = "admin"
                else:
                    db.session.add(User(username=username, role="admin",
                                        password_hash=generate_password_hash(password)))
                db.session.commit()


init_db()

if __name__ == "__main__":
    app.run(debug=True, port=int(os.environ.get("PORT", 5000)))