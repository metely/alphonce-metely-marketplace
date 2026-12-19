import hmac
import logging
import os
import re
import secrets
import sqlite3
import warnings
from datetime import datetime
from decimal import Decimal, InvalidOperation
from functools import wraps
from io import BytesIO
from pathlib import Path

import qrcode
from PIL import Image, ImageOps, UnidentifiedImageError
from flask import (
    Flask,
    abort,
    flash,
    g,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

from database import (
    get_admin_by_username,
    get_admin_count,
    get_admin_listings,
    get_homepage_images,
    get_customer_by_id,
    get_customer_by_username,
    get_customer_applications,
    get_listings,
    get_pending_mysql_sync_count,
    get_seller_by_username,
    get_seller_count,
    approve_customer,
    initialize_sqlite_database,
    insert_customer,
    insert_listing,
    insert_seller,
    insert_admin,
    sync_pending_to_mysql,
    update_customer_payment_reference,
)

app = Flask(__name__)
# cloudflared is the only proxy; Waitress listens on loopback.
app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1)
app.secret_key = os.getenv("SECRET_KEY") or secrets.token_hex(32)
app.config.update(
    MAX_CONTENT_LENGTH=5 * 1024 * 1024,
    UPLOAD_FOLDER=str(Path(__file__).resolve().parent / "static" / "uploads"),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=(
        os.getenv("SESSION_COOKIE_SECURE", "false").lower() == "true"
    ),
)

PRODUCT_CATEGORIES = {
    "kompyuta": "Kompyuta",
    "magari": "Magari",
    "urembo": "Urembo",
    "vito": "Vito vya thamani",
}
CUSTOMER_PAYMENT_AMOUNT = 10_000
CUSTOMER_PAYMENT_METHOD = "Tigo Pesa"
CUSTOMER_PAYMENT_PHONE = "0713958020"
ALLOWED_IMAGE_FORMATS = {"JPEG", "PNG", "WEBP"}
MAX_IMAGE_PIXELS = 20_000_000


def create_csrf_token():
    token = session.get("_csrf_token")
    if token is None:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


app.jinja_env.globals["csrf_token"] = create_csrf_token


@app.context_processor
def inject_current_year():
    return {"current_year": datetime.now().year}


def validate_csrf_token():
    submitted = request.form.get("csrf_token", "")
    expected = session.get("_csrf_token", "")
    if not submitted or not expected or not hmac.compare_digest(submitted, expected):
        abort(400, description="Fomu imeisha muda au si sahihi. Tafadhali jaribu tena.")


class InvalidProductImage(ValueError):
    pass


def process_product_image(upload):
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(upload.stream) as image:
                if image.format not in ALLOWED_IMAGE_FORMATS:
                    raise InvalidProductImage
                if image.width * image.height > MAX_IMAGE_PIXELS:
                    raise InvalidProductImage
                image.load()
                image = ImageOps.exif_transpose(image)
                image.thumbnail((1600, 1600))
                has_alpha = "A" in image.getbands() or "transparency" in image.info
                image = image.convert("RGBA" if has_alpha else "RGB")
                output = BytesIO()
                image.save(output, format="WEBP", quality=85, method=6)
                return output.getvalue()
    except InvalidProductImage:
        raise
    except (
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        OSError,
        UnidentifiedImageError,
        ValueError,
    ) as error:
        raise InvalidProductImage from error


def save_product_image(image_data):
    upload_directory = Path(app.config["UPLOAD_FOLDER"])
    upload_directory.mkdir(parents=True, exist_ok=True)
    filename = f"{secrets.token_hex(16)}.webp"
    image_path = upload_directory / filename
    with image_path.open("xb") as image_file:
        image_file.write(image_data)
    return filename, image_path


def admin_required(view):
    @wraps(view)
    def wrapped_view(*args, **kwargs):
        if not session.get("admin_user_id"):
            return redirect(url_for("admin_login"))
        return view(*args, **kwargs)

    return wrapped_view


def seller_required(view):
    @wraps(view)
    def wrapped_view(*args, **kwargs):
        if not session.get("seller_user_id"):
            flash("Ingia au jiandikishe kama muuzaji kabla ya kuchapisha tangazo.", "error")
            return redirect(url_for("seller_login"))
        return view(*args, **kwargs)

    return wrapped_view


def customer_required(approved=False):
    def decorator(view):
        @wraps(view)
        def wrapped_view(*args, **kwargs):
            customer_id = session.get("customer_user_id")
            if not customer_id:
                flash("Jisajili au ingia kama mteja ili kuendelea.", "error")
                return redirect(url_for("customer_login"))

            try:
                customer = get_customer_by_id(customer_id)
            except sqlite3.Error:
                app.logger.exception("Could not verify customer account status.")
                return (
                    render_template(
                        "error.html",
                        title="Database haipatikani",
                        message="Hali ya akaunti haikuweza kuthibitishwa. Tafadhali jaribu tena.",
                    ),
                    503,
                )

            if not customer:
                session.pop("customer_user_id", None)
                session.pop("customer_username", None)
                flash("Akaunti haikupatikana. Tafadhali jisajili tena.", "error")
                return redirect(url_for("customer_register"))

            session["customer_username"] = customer["username"]
            g.customer_account = customer
            if approved and customer["status"] != "approved":
                flash("Akaunti yako inasubiri uhakiki wa malipo na admin.", "error")
                return redirect(url_for("customer_payment_status"))
            return view(*args, **kwargs)

        return wrapped_view

    return decorator


@app.context_processor
def inject_account_state():
    return {
        "seller_user": session.get("seller_username"),
        "admin_user": session.get("admin_username"),
        "customer_user": session.get("customer_username"),
    }


@app.get("/")
def home():
    initialize_sqlite_database()
    try:
        homepage_images = get_homepage_images()
    except sqlite3.Error:
        app.logger.exception("Could not load homepage product images.")
        return (
            render_template(
                "error.html",
                title="Database haipatikani",
                message="Picha za bidhaa hazikuweza kupakiwa. Tafadhali jaribu tena baadaye.",
            ),
            503,
        )
    return render_template(
        "index.html",
        categories=PRODUCT_CATEGORIES,
        featured_listings=homepage_images["featured"],
        category_images=homepage_images["by_category"],
    )


@app.get("/qr.png")
def marketplace_qr():
    image = qrcode.make(request.url_root)
    output = BytesIO()
    try:
        image.save(output, format="PNG")
    finally:
        image.close()
    output.seek(0)
    return send_file(
        output,
        mimetype="image/png",
        download_name="metely-chimbo-qr.png",
        max_age=0,
    )


@app.route("/admin/setup", methods=["GET", "POST"])
def admin_setup():
    try:
        if get_admin_count():
            return redirect(url_for("admin_login"))
    except sqlite3.Error:
        app.logger.exception("Could not inspect admin setup state.")
        return render_template("error.html", title="Database haipatikani", message="Tafadhali jaribu tena baadaye."), 503

    if request.method == "GET":
        return render_template("admin_setup.html")

    validate_csrf_token()
    username = request.form.get("username", "").strip().lower()
    password = request.form.get("password", "")
    if not re.fullmatch(r"[a-z0-9_.-]{3,50}", username):
        flash("Jina la admin linatakiwa herufi/chiffra 3 hadi 50.", "error")
        return render_template("admin_setup.html"), 400
    if len(password) < 12 or len(password) > 256:
        flash("Password ya admin lazima iwe angalau herufi 12.", "error")
        return render_template("admin_setup.html"), 400

    try:
        admin_id = insert_admin(username, generate_password_hash(password))
    except sqlite3.Error:
        app.logger.exception("Could not create the first admin account.")
        flash("Akaunti ya admin haikuundwa. Tafadhali jaribu tena.", "error")
        return render_template("admin_setup.html"), 503

    session.clear()
    session["admin_user_id"] = admin_id
    session["admin_username"] = username
    flash("Akaunti ya admin imeundwa.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if request.method == "GET":
        if session.get("admin_user_id"):
            return redirect(url_for("admin_dashboard"))
        return render_template("admin_login.html")

    validate_csrf_token()
    username = request.form.get("username", "").strip().lower()
    password = request.form.get("password", "")
    if (
        not re.fullmatch(r"[a-z0-9_.-]{3,50}", username)
        or not password
        or len(password) > 256
    ):
        flash("Jina la mtumiaji au password si sahihi.", "error")
        return render_template("admin_login.html"), 401

    try:
        admin = get_admin_by_username(username)
    except sqlite3.Error:
        app.logger.exception("Could not verify the admin login.")
        flash("Admin login haipatikani kwa sasa. Hakikisha database ya SQLite inapatikana.", "error")
        return render_template("admin_login.html"), 503

    if not admin or not check_password_hash(admin["password_hash"], password):
        flash("Jina la mtumiaji au password si sahihi.", "error")
        return render_template("admin_login.html"), 401

    session.clear()
    session["admin_user_id"] = admin["id"]
    session["admin_username"] = admin["username"]
    return redirect(url_for("admin_dashboard"))


@app.get("/admin")
@admin_required
def admin_dashboard():
    try:
        listings = get_admin_listings()
        pending_sync_count = get_pending_mysql_sync_count()
        seller_count = get_seller_count()
        customer_applications = get_customer_applications()
    except sqlite3.Error:
        app.logger.exception("Could not load the admin dashboard.")
        flash("Taarifa za dashboard hazikuweza kupakiwa kutoka SQLite.", "error")
        return (
            render_template(
                "admin_dashboard.html",
                listings=[],
                categories=PRODUCT_CATEGORIES,
                pending_sync_count=None,
                seller_count=0,
                customer_applications=[],
            ),
            503,
        )
    return render_template(
        "admin_dashboard.html",
        listings=listings,
        categories=PRODUCT_CATEGORIES,
        pending_sync_count=pending_sync_count,
        seller_count=seller_count,
        customer_applications=customer_applications,
    )


@app.post("/admin/customers/<int:customer_id>/approve")
@admin_required
def admin_approve_customer(customer_id):
    validate_csrf_token()
    try:
        approved = approve_customer(customer_id)
    except sqlite3.Error:
        app.logger.exception("Could not approve customer account.")
        flash("Akaunti haikuidhinishwa. Tafadhali jaribu tena.", "error")
        return redirect(url_for("admin_dashboard"))

    if approved:
        flash("Malipo yamehakikiwa na akaunti ya mteja imeidhinishwa.", "success")
    else:
        flash("Akaunti haipo au tayari imeidhinishwa.", "error")
    return redirect(url_for("admin_dashboard"))


@app.post("/admin/logout")
@admin_required
def admin_logout():
    validate_csrf_token()
    session.clear()
    flash("Umetoka kwenye akaunti ya admin.", "success")
    return redirect(url_for("admin_login"))


@app.route("/mteja/jisajili", methods=["GET", "POST"])
def customer_register():
    if request.method == "GET":
        if session.get("customer_user_id"):
            return redirect(url_for("customer_payment_status"))
        return render_template(
            "customer_auth.html",
            mode="register",
            payment_amount=CUSTOMER_PAYMENT_AMOUNT,
            payment_method=CUSTOMER_PAYMENT_METHOD,
            payment_phone=CUSTOMER_PAYMENT_PHONE,
        )

    validate_csrf_token()
    username = request.form.get("username", "").strip().lower()
    password = request.form.get("password", "")
    display_name = request.form.get("display_name", "").strip()
    phone_input = request.form.get("phone", "").strip()
    phone = re.sub(r"[\s()+-]", "", phone_input)
    payment_reference = re.sub(
        r"\s+",
        "",
        request.form.get("payment_reference", ""),
    ).upper()

    errors = []
    if not re.fullmatch(r"[a-z0-9_.-]{3,50}", username):
        errors.append("Jina la mtumiaji linatakiwa herufi/chiffra 3 hadi 50.")
    if len(password) < 12 or len(password) > 256:
        errors.append("Password lazima iwe angalau herufi 12.")
    if not display_name or len(display_name) > 100:
        errors.append("Jina la mteja linahitajika.")
    if not re.fullmatch(r"\d{7,15}", phone):
        errors.append("Weka namba ya simu yenye tarakimu 7 hadi 15.")
    if not re.fullmatch(r"[A-Z0-9-]{4,50}", payment_reference):
        errors.append("Weka msimbo halali wa muamala (herufi/namba 4 hadi 50).")

    if errors:
        for error in errors:
            flash(error, "error")
        return (
            render_template(
                "customer_auth.html",
                mode="register",
                payment_amount=CUSTOMER_PAYMENT_AMOUNT,
                payment_method=CUSTOMER_PAYMENT_METHOD,
                payment_phone=CUSTOMER_PAYMENT_PHONE,
            ),
            400,
        )

    try:
        customer_id = insert_customer(
            username,
            generate_password_hash(password),
            display_name,
            phone,
            payment_reference,
        )
    except sqlite3.IntegrityError:
        flash(
            "Jina la mtumiaji au msimbo huu wa muamala tayari umetumika.",
            "error",
        )
        return (
            render_template(
                "customer_auth.html",
                mode="register",
                payment_amount=CUSTOMER_PAYMENT_AMOUNT,
                payment_method=CUSTOMER_PAYMENT_METHOD,
                payment_phone=CUSTOMER_PAYMENT_PHONE,
            ),
            409,
        )
    except sqlite3.Error:
        app.logger.exception("Could not register customer.")
        flash("Usajili haukukamilika. Tafadhali jaribu tena.", "error")
        return (
            render_template(
                "customer_auth.html",
                mode="register",
                payment_amount=CUSTOMER_PAYMENT_AMOUNT,
                payment_method=CUSTOMER_PAYMENT_METHOD,
                payment_phone=CUSTOMER_PAYMENT_PHONE,
            ),
            503,
        )

    session.clear()
    session["customer_user_id"] = customer_id
    session["customer_username"] = username
    flash("Usajili umepokelewa. Akaunti itafunguliwa baada ya uhakiki wa malipo.", "success")
    return redirect(url_for("customer_payment_status"))


@app.route("/mteja/ingia", methods=["GET", "POST"])
def customer_login():
    if request.method == "GET":
        if session.get("customer_user_id"):
            return redirect(url_for("customer_payment_status"))
        return render_template("customer_auth.html", mode="login")

    validate_csrf_token()
    username = request.form.get("username", "").strip().lower()
    password = request.form.get("password", "")
    if (
        not re.fullmatch(r"[a-z0-9_.-]{3,50}", username)
        or not password
        or len(password) > 256
    ):
        flash("Jina la mtumiaji au password si sahihi.", "error")
        return render_template("customer_auth.html", mode="login"), 401

    try:
        customer = get_customer_by_username(username)
    except sqlite3.Error:
        app.logger.exception("Could not verify customer login.")
        flash("Kuingia hakupatikani kwa sasa.", "error")
        return render_template("customer_auth.html", mode="login"), 503

    if not customer or not check_password_hash(
        customer["password_hash"],
        password,
    ):
        flash("Jina la mtumiaji au password si sahihi.", "error")
        return render_template("customer_auth.html", mode="login"), 401

    session.clear()
    session["customer_user_id"] = customer["id"]
    session["customer_username"] = customer["username"]
    if customer["status"] == "approved":
        return redirect(url_for("buyers"))
    return redirect(url_for("customer_payment_status"))


@app.get("/mteja/hali")
@customer_required()
def customer_payment_status():
    return render_template(
        "customer_payment_status.html",
        customer=g.customer_account,
        payment_amount=CUSTOMER_PAYMENT_AMOUNT,
        payment_method=CUSTOMER_PAYMENT_METHOD,
        payment_phone=CUSTOMER_PAYMENT_PHONE,
    )


@app.post("/mteja/msimbo")
@customer_required()
def customer_update_payment_reference():
    validate_csrf_token()
    if g.customer_account["status"] == "approved":
        flash("Akaunti yako tayari imeidhinishwa.", "success")
        return redirect(url_for("buyers"))

    payment_reference = re.sub(
        r"\s+",
        "",
        request.form.get("payment_reference", ""),
    ).upper()
    if not re.fullmatch(r"[A-Z0-9-]{4,50}", payment_reference):
        flash("Weka msimbo halali wa muamala (herufi/namba 4 hadi 50).", "error")
        return redirect(url_for("customer_payment_status"))

    try:
        updated = update_customer_payment_reference(
            g.customer_account["id"],
            payment_reference,
        )
    except sqlite3.IntegrityError:
        flash("Msimbo huu wa muamala tayari umetumika.", "error")
        return redirect(url_for("customer_payment_status"))
    except sqlite3.Error:
        app.logger.exception("Could not update customer payment reference.")
        flash("Msimbo haukuhifadhiwa. Tafadhali jaribu tena.", "error")
        return redirect(url_for("customer_payment_status"))

    if updated:
        flash("Msimbo mpya umepokelewa kwa uhakiki.", "success")
    else:
        flash("Msimbo haukubadilishwa. Tafadhali ingia tena.", "error")
    return redirect(url_for("customer_payment_status"))


@app.post("/mteja/toka")
@customer_required()
def customer_logout():
    validate_csrf_token()
    session.clear()
    flash("Umetoka kwenye akaunti ya mteja.", "success")
    return redirect(url_for("customer_login"))


@app.get("/wanunuzi")
@customer_required(approved=True)
def buyers():
    category = request.args.get("category", "").strip()
    search = request.args.get("q", "").strip()
    if category and category not in PRODUCT_CATEGORIES:
        abort(400, description="Aina ya bidhaa uliyochagua haipo.")
    if len(search) > 100:
        abort(400, description="Tafuta kwa maneno yasiyozidi herufi 100.")

    try:
        listings = get_listings(category, search)
    except sqlite3.Error:
        app.logger.exception("Could not load marketplace listings.")
        return (
            render_template(
                "buyers.html",
                categories=PRODUCT_CATEGORIES,
                listings=[],
                category=category,
                search=search,
                database_error=True,
            ),
            503,
        )

    return render_template(
        "buyers.html",
        categories=PRODUCT_CATEGORIES,
        listings=listings,
        category=category,
        search=search,
        database_error=False,
    )


@app.route("/jiandikishe-muuzaji", methods=["GET", "POST"])
def seller_register():
    if request.method == "GET":
        if session.get("seller_user_id"):
            return redirect(url_for("sellers"))
        return render_template("seller_auth.html", mode="register")

    validate_csrf_token()
    username = request.form.get("username", "").strip().lower()
    password = request.form.get("password", "")
    display_name = request.form.get("display_name", "").strip()
    phone_input = request.form.get("phone", "").strip()
    phone = re.sub(r"[\s()+-]", "", phone_input)

    errors = []
    if not re.fullmatch(r"[a-z0-9_.-]{3,50}", username):
        errors.append("Jina la mtumiaji linatakiwa herufi/chiffra 3 hadi 50.")
    if len(password) < 12 or len(password) > 256:
        errors.append("Password lazima iwe angalau herufi 12.")
    if not display_name or len(display_name) > 100:
        errors.append("Jina la muuzaji linahitajika.")
    if not re.fullmatch(r"\d{7,15}", phone):
        errors.append("Weka namba ya simu yenye tarakimu 7 hadi 15.")

    if errors:
        for error in errors:
            flash(error, "error")
        return render_template("seller_auth.html", mode="register"), 400

    try:
        seller_id = insert_seller(
            username,
            generate_password_hash(password),
            display_name,
            phone,
        )
    except sqlite3.IntegrityError:
        flash("Jina la mtumiaji hili tayari limesajiliwa.", "error")
        return render_template("seller_auth.html", mode="register"), 409
    except sqlite3.Error:
        app.logger.exception("Could not register seller.")
        flash("Usajili haukukamilika. Tafadhali jaribu tena.", "error")
        return render_template("seller_auth.html", mode="register"), 503

    session.clear()
    session["seller_user_id"] = seller_id
    session["seller_username"] = username
    session["seller_display_name"] = display_name
    session["seller_phone"] = phone
    flash("Usajili umekamilika. Sasa unaweza kuchapisha tangazo.", "success")
    return redirect(url_for("sellers"))


@app.route("/ingia-muuzaji", methods=["GET", "POST"])
def seller_login():
    if request.method == "GET":
        if session.get("seller_user_id"):
            return redirect(url_for("sellers"))
        return render_template("seller_auth.html", mode="login")

    validate_csrf_token()
    username = request.form.get("username", "").strip().lower()
    password = request.form.get("password", "")
    try:
        seller = get_seller_by_username(username)
    except sqlite3.Error:
        app.logger.exception("Could not verify seller login.")
        flash("Kuingia hakupatikani kwa sasa.", "error")
        return render_template("seller_auth.html", mode="login"), 503

    if not seller or not check_password_hash(seller["password_hash"], password):
        flash("Jina la mtumiaji au password si sahihi.", "error")
        return render_template("seller_auth.html", mode="login"), 401

    session.clear()
    session["seller_user_id"] = seller["id"]
    session["seller_username"] = seller["username"]
    session["seller_display_name"] = seller["display_name"]
    session["seller_phone"] = seller["phone"]
    return redirect(url_for("sellers"))


@app.post("/toka-muuzaji")
@seller_required
def seller_logout():
    validate_csrf_token()
    session.clear()
    flash("Umetoka kwenye akaunti ya muuzaji.", "success")
    return redirect(url_for("seller_login"))


@app.get("/wauzaji")
@seller_required
def sellers():
    return render_template("sellers.html", categories=PRODUCT_CATEGORIES)


@app.post("/wauzaji")
@seller_required
def create_listing():
    validate_csrf_token()
    form = request.form
    title = form.get("title", "").strip()
    category = form.get("category", "").strip()
    seller_name = form.get("seller_name", "").strip()
    phone_input = form.get("phone", "").strip()
    location = form.get("location", "").strip()
    description = form.get("description", "").strip()
    price_input = form.get("price", "").strip()
    phone = re.sub(r"[\s()+-]", "", phone_input)

    errors = []
    if not title or len(title) > 120:
        errors.append("Jina la bidhaa linahitajika (herufi 1 hadi 120).")
    if category not in PRODUCT_CATEGORIES:
        errors.append("Chagua aina sahihi ya bidhaa.")
    if not seller_name or len(seller_name) > 100:
        errors.append("Jina la muuzaji linahitajika (herufi 1 hadi 100).")
    if not re.fullmatch(r"\d{7,15}", phone):
        errors.append("Weka namba ya simu yenye tarakimu 7 hadi 15, pamoja na kodi ya nchi.")
    if not location or len(location) > 120:
        errors.append("Eneo linahitajika (herufi 1 hadi 120).")
    if len(description) > 2000:
        errors.append("Maelezo yasizidi herufi 2000.")

    try:
        price = Decimal(price_input)
        if not price.is_finite() or price <= 0 or price > Decimal("9999999999999.99"):
            raise InvalidOperation
        price = price.quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        errors.append("Weka bei halali iliyo zaidi ya sifuri kwa TZS.")
        price = None

    image_data = None
    uploaded_image = request.files.get("image")
    if uploaded_image and uploaded_image.filename:
        try:
            image_data = process_product_image(uploaded_image)
        except InvalidProductImage:
            errors.append(
                "Picha si halali au haijaungwa mkono. Tumia JPEG, PNG au WebP "
                "ndani ya MB 5."
            )

    if errors:
        for error in errors:
            flash(error, "error")
        return render_template("sellers.html", categories=PRODUCT_CATEGORIES), 400

    image_filename = None
    image_path = None
    if image_data is not None:
        try:
            image_filename, image_path = save_product_image(image_data)
        except OSError:
            app.logger.exception("Could not save an uploaded product image.")
            flash("Picha haikuweza kuhifadhiwa. Tafadhali jaribu tena.", "error")
            return render_template("sellers.html", categories=PRODUCT_CATEGORIES), 503

    try:
        insert_listing(
            title,
            category,
            seller_name,
            phone,
            price,
            location,
            description,
            image_filename=image_filename,
        )
    except sqlite3.Error:
        if image_path is not None:
            try:
                image_path.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                app.logger.exception(
                    "Could not remove product image after listing save failed."
                )
        app.logger.exception("Could not save a marketplace listing in SQLite.")
        flash("Tangazo halijahifadhiwa. Hakikisha database ya SQLite inapatikana.", "error")
        return render_template("sellers.html", categories=PRODUCT_CATEGORIES), 503

    try:
        sync_pending_to_mysql()
        pending_sync_count = get_pending_mysql_sync_count()
    except sqlite3.Error:
        app.logger.exception("Listing was saved locally but MySQL sync status is unavailable.")
        pending_sync_count = None

    if pending_sync_count is None:
        flash(
            "Tangazo limehifadhiwa kwenye SQLite. Hali ya nakala ya MySQL "
            "haikuweza kuthibitishwa; kagua dashboard ya admin.",
            "success",
        )
    elif pending_sync_count:
        flash(
            "Tangazo limehifadhiwa kwenye SQLite. Nakala ya MySQL itasawazishwa "
            "MySQL itakapopatikana.",
            "success",
        )
    else:
        flash(
            "Tangazo limehifadhiwa kwenye SQLite na nakala ya MySQL imesasishwa.",
            "success",
        )
    return redirect(url_for("sellers"))


@app.errorhandler(400)
def bad_request(error):
    return (
        render_template(
            "error.html",
            title="Ombi si sahihi",
            message=error.description,
        ),
        400,
    )


@app.errorhandler(413)
def request_entity_too_large(error):
    return (
        render_template(
            "error.html",
            title="Picha ni kubwa mno",
            message="Pakia picha isiyozidi MB 5.",
        ),
        413,
    )


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    app.run(host="127.0.0.1", port=int(os.getenv("PORT", "5000")), debug=False)
