import json
import os
import sqlite3
import tempfile
import unittest
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock, patch

import app as marketplace
import database as marketplace_database
import mysql.connector
from PIL import Image
from werkzeug.security import check_password_hash, generate_password_hash

import create_admin as admin_setup


class MarketplaceTests(unittest.TestCase):
    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        self.sqlite_path = str(Path(self.temp_directory.name) / "market.sqlite3")
        sqlite_environment = patch.dict(
            os.environ,
            {"SQLITE_PATH": self.sqlite_path},
        )
        sqlite_environment.start()
        self.addCleanup(self.temp_directory.cleanup)
        self.addCleanup(sqlite_environment.stop)
        previous_upload_folder = marketplace.app.config["UPLOAD_FOLDER"]
        self.addCleanup(
            marketplace.app.config.__setitem__,
            "UPLOAD_FOLDER",
            previous_upload_folder,
        )
        marketplace.app.config["UPLOAD_FOLDER"] = str(
            Path(self.temp_directory.name) / "uploads"
        )
        marketplace.app.config.update(TESTING=True, SECRET_KEY="test-secret")
        self.client = marketplace.app.test_client()
        customer_id = marketplace_database.insert_customer(
            "approvedbuyer",
            generate_password_hash("approved buyer passphrase"),
            "Mteja Aliyeidhinishwa",
            "255712345678",
            "APPROVED01",
        )
        self.assertTrue(marketplace_database.approve_customer(customer_id))
        with self.client.session_transaction() as browser_session:
            browser_session["seller_user_id"] = 1
            browser_session["seller_username"] = "asha"
            browser_session["seller_display_name"] = "Asha"
            browser_session["seller_phone"] = "255712345678"
            browser_session["customer_user_id"] = customer_id
            browser_session["customer_username"] = "approvedbuyer"

    def test_homepage_shows_market_categories(self):
        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Kompyuta", response.data)
        self.assertIn(b"Magari", response.data)
        self.assertIn(b"Vito vya thamani", response.data)
        self.assertIn(b"/qr.png", response.data)

    def test_homepage_uses_latest_uploaded_product_images(self):
        marketplace_database.insert_listing(
            "Laptop ya zamani",
            "kompyuta",
            "Asha",
            "255712345678",
            Decimal("100"),
            "Dar es Salaam",
            "",
            image_filename="old-product.webp",
        )
        marketplace_database.insert_listing(
            "Laptop mpya",
            "kompyuta",
            "Asha",
            "255712345678",
            Decimal("200"),
            "Dar es Salaam",
            "",
            image_filename="new-product.webp",
        )

        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        newest_image = b"/static/uploads/new-product.webp"
        older_image = b"/static/uploads/old-product.webp"
        self.assertIn(newest_image, response.data)
        self.assertIn(b"Laptop mpya", response.data)
        self.assertEqual(response.data.count(newest_image), 2)
        self.assertLess(response.data.index(newest_image), response.data.index(older_image))

    def test_marketplace_qr_is_a_png_for_current_origin(self):
        with patch.object(
            marketplace.qrcode,
            "make",
            wraps=marketplace.qrcode.make,
        ) as make_qr:
            response = self.client.get(
                "/qr.png",
                headers={
                    "X-Forwarded-Proto": "https",
                    "X-Forwarded-Host": "marketplace.example",
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "image/png")
        self.assertIn("metely-chimbo-qr.png", response.headers["Content-Disposition"])
        self.assertTrue(response.data.startswith(b"\x89PNG\r\n\x1a\n"))
        make_qr.assert_called_once_with("https://marketplace.example/")
        response.close()

    def test_sqlite_adds_image_column_to_existing_database(self):
        connection = sqlite3.connect(self.sqlite_path)
        legacy_schema = marketplace_database.SQLITE_SCHEMA.replace(
            "    image_filename TEXT,\n",
            "",
        )
        connection.executescript(legacy_schema)
        connection.close()

        connection = marketplace_database.get_sqlite_connection()
        try:
            columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(listings)")
            }
        finally:
            connection.close()

        self.assertIn("image_filename", columns)

    def test_sqlite_adds_customer_table_to_existing_database(self):
        connection = sqlite3.connect(self.sqlite_path)
        connection.executescript(marketplace_database.SQLITE_SCHEMA)
        connection.execute("DROP TABLE customer_users")
        connection.commit()
        connection.close()

        connection = marketplace_database.get_sqlite_connection()
        try:
            tables = {
                row["name"]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
        finally:
            connection.close()

        self.assertIn("customer_users", tables)

    def test_homepage_category_photos_are_available(self):
        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        for category in marketplace.PRODUCT_CATEGORIES:
            with self.subTest(category=category):
                image = self.client.get(f"/static/images/{category}.jpg")
                self.assertEqual(image.status_code, 200)
                self.assertEqual(image.mimetype, "image/jpeg")
                self.assertEqual(image.data[:3], b"\xff\xd8\xff")
                self.assertIn(f"/static/images/{category}.jpg".encode(), response.data)
                image.close()

    @patch.object(marketplace, "get_listings", return_value=[])
    def test_buyer_page_filters_by_category(self, get_listings):
        response = self.client.get("/wanunuzi?category=magari&q=Toyota")

        self.assertEqual(response.status_code, 200)
        get_listings.assert_called_once_with("magari", "Toyota")
        self.assertIn(b"Magari", response.data)

    @patch.object(marketplace, "get_listings")
    def test_buyer_page_rejects_unknown_category(self, get_listings):
        response = self.client.get("/wanunuzi?category=not-a-category")

        self.assertEqual(response.status_code, 400)
        get_listings.assert_not_called()

    def test_customer_registration_collects_payment_code_and_waits_for_approval(self):
        with self.client.session_transaction() as browser_session:
            browser_session.clear()

        registration_page = self.client.get("/mteja/jisajili")
        self.assertEqual(registration_page.status_code, 200)
        self.assertIn(b"Tigo Pesa: 0713958020", registration_page.data)
        self.assertIn(b"TSh 10,000", registration_page.data)
        with self.client.session_transaction() as browser_session:
            csrf_token = browser_session["_csrf_token"]

        response = self.client.post(
            "/mteja/jisajili",
            data={
                "csrf_token": csrf_token,
                "username": "NewBuyer",
                "password": "secure customer passphrase",
                "display_name": "Mteja Mpya",
                "phone": "+255 712 345 678",
                "payment_reference": " abcd1234 ",
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/mteja/hali")
        customer = marketplace_database.get_customer_by_username("newbuyer")
        self.assertEqual(customer["status"], "pending")
        self.assertEqual(customer["payment_reference"], "ABCD1234")
        self.assertTrue(
            check_password_hash(
                customer["password_hash"],
                "secure customer passphrase",
            )
        )
        buyer_page = self.client.get("/wanunuzi")
        self.assertEqual(buyer_page.status_code, 302)
        self.assertEqual(buyer_page.headers["Location"], "/mteja/hali")

        with self.client.session_transaction() as browser_session:
            browser_session.clear()
        self.client.get("/mteja/ingia")
        with self.client.session_transaction() as browser_session:
            login_csrf_token = browser_session["_csrf_token"]
        login_response = self.client.post(
            "/mteja/ingia",
            data={
                "csrf_token": login_csrf_token,
                "username": "newbuyer",
                "password": "secure customer passphrase",
            },
        )
        self.assertEqual(login_response.headers["Location"], "/mteja/hali")

    def test_pending_customer_can_resubmit_payment_code(self):
        customer_id = marketplace_database.insert_customer(
            "pendingbuyer",
            generate_password_hash("pending buyer passphrase"),
            "Mteja Anayesubiri",
            "255712345678",
            "OLDREF01",
        )
        with self.client.session_transaction() as browser_session:
            browser_session.clear()
            browser_session["customer_user_id"] = customer_id

        self.client.get("/mteja/hali")
        with self.client.session_transaction() as browser_session:
            csrf_token = browser_session["_csrf_token"]
        response = self.client.post(
            "/mteja/msimbo",
            data={
                "csrf_token": csrf_token,
                "payment_reference": "NEWREF02",
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            marketplace_database.get_customer_by_username("pendingbuyer")[
                "payment_reference"
            ],
            "NEWREF02",
        )

    def test_seller_form_accepts_product_images(self):
        response = self.client.get("/wauzaji")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'enctype="multipart/form-data"', response.data)
        self.assertIn(b'name="image" type="file"', response.data)
        self.assertIn(b'accept="image/jpeg,image/png,image/webp"', response.data)

    def test_seller_listing_page_requires_registered_session(self):
        with self.client.session_transaction() as browser_session:
            browser_session.clear()

        response = self.client.get("/wauzaji")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/ingia-muuzaji")

    def test_seller_can_register_and_publish(self):
        with self.client.session_transaction() as browser_session:
            browser_session.clear()
        self.client.get("/jiandikishe-muuzaji")
        with self.client.session_transaction() as browser_session:
            csrf_token = browser_session["_csrf_token"]
        response = self.client.post(
            "/jiandikishe-muuzaji",
            data={
                "csrf_token": csrf_token,
                "username": "AshaSeller",
                "password": "secure passphrase",
                "display_name": "Asha",
                "phone": "255712345678",
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/wauzaji")
        seller = marketplace_database.get_seller_by_username("ashaseller")
        self.assertIsNotNone(seller)
        self.assertTrue(check_password_hash(seller["password_hash"], "secure passphrase"))

    @patch.object(marketplace, "sync_pending_to_mysql", return_value=0)
    def test_seller_can_publish_listing_to_sqlite(self, sync_to_mysql):
        self.client.get("/wauzaji")
        with self.client.session_transaction() as browser_session:
            csrf_token = browser_session["_csrf_token"]
        response = self.client.post(
            "/wauzaji",
            data={
                "csrf_token": csrf_token,
                "title": "Laptop Dell",
                "category": "kompyuta",
                "seller_name": "Asha",
                "phone": "+255 712 345 678",
                "price": "850000",
                "location": "Dar es Salaam",
                "description": "Laptop nzuri",
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/wauzaji")
        listings = marketplace_database.get_listings()
        self.assertEqual(listings[0]["phone"], "255712345678")
        self.assertEqual(listings[0]["price"], Decimal("850000.00"))
        self.assertEqual(marketplace_database.get_pending_mysql_sync_count(), 1)
        sync_to_mysql.assert_called_once_with()

    @patch.object(marketplace, "sync_pending_to_mysql", return_value=0)
    def test_seller_uploads_and_displays_optimized_product_image(self, sync_to_mysql):
        self.client.get("/wauzaji")
        with self.client.session_transaction() as browser_session:
            csrf_token = browser_session["_csrf_token"]
        image_data = BytesIO()
        Image.new("RGB", (48, 32), color=(30, 120, 80)).save(
            image_data,
            format="PNG",
        )
        image_data.seek(0)

        response = self.client.post(
            "/wauzaji",
            data={
                "csrf_token": csrf_token,
                "title": "Laptop Dell",
                "category": "kompyuta",
                "seller_name": "Asha",
                "phone": "255712345678",
                "price": "850000",
                "location": "Dar es Salaam",
                "description": "Laptop nzuri",
                "image": (image_data, "laptop.png"),
            },
            content_type="multipart/form-data",
        )
        image_data.close()

        self.assertEqual(response.status_code, 302)
        listing = marketplace_database.get_listings()[0]
        self.assertRegex(listing["image_filename"], r"^[a-f0-9]{32}\.webp$")
        image_path = Path(marketplace.app.config["UPLOAD_FOLDER"]) / listing[
            "image_filename"
        ]
        with Image.open(image_path) as saved_image:
            self.assertEqual(saved_image.format, "WEBP")
            self.assertEqual(saved_image.size, (48, 32))
        buyer_page = self.client.get("/wanunuzi")
        self.assertIn(
            f"/static/uploads/{listing['image_filename']}".encode(),
            buyer_page.data,
        )
        response.close()
        buyer_page.close()
        sync_to_mysql.assert_called_once_with()

    def test_invalid_product_image_is_rejected_without_saving_listing(self):
        self.client.get("/wauzaji")
        with self.client.session_transaction() as browser_session:
            csrf_token = browser_session["_csrf_token"]

        uploaded_image = BytesIO(b"not an image")
        response = self.client.post(
            "/wauzaji",
            data={
                "csrf_token": csrf_token,
                "title": "Laptop Dell",
                "category": "kompyuta",
                "seller_name": "Asha",
                "phone": "255712345678",
                "price": "850000",
                "location": "Dar es Salaam",
                "description": "Laptop nzuri",
                "image": (uploaded_image, "laptop.jpg"),
            },
            content_type="multipart/form-data",
        )
        uploaded_image.close()

        self.assertEqual(response.status_code, 400)
        self.assertIn("Picha si halali".encode(), response.data)
        self.assertEqual(marketplace_database.get_listings(), [])
        self.assertFalse(Path(marketplace.app.config["UPLOAD_FOLDER"]).exists())
        response.close()

    def test_listing_upload_rejects_request_over_size_limit(self):
        response = self.client.post(
            "/wauzaji",
            data=b"",
            content_type="multipart/form-data; boundary=large-test",
            environ_overrides={
                "CONTENT_LENGTH": str(5 * 1024 * 1024 + 1),
            },
        )

        self.assertEqual(response.status_code, 413)
        self.assertIn("Pakia picha isiyozidi MB 5".encode(), response.data)
        response.close()

    def test_seller_post_requires_csrf_token(self):
        response = self.client.post("/wauzaji", data={"title": "Laptop"})

        self.assertEqual(response.status_code, 400)

    def test_invalid_listing_does_not_write_to_database(self):
        self.client.get("/wauzaji")
        with self.client.session_transaction() as browser_session:
            csrf_token = browser_session["_csrf_token"]
        response = self.client.post(
            "/wauzaji",
            data={
                "csrf_token": csrf_token,
                "title": "Laptop",
                "category": "kompyuta",
                "seller_name": "Asha",
                "phone": "not-a-phone",
                "price": "-10",
                "location": "Dar es Salaam",
                "description": "",
            },
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("Weka bei halali".encode(), response.data)
        self.assertEqual(marketplace_database.get_listings(), [])

    def test_admin_dashboard_requires_login(self):
        response = self.client.get("/admin")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/admin/login")

    def test_first_admin_can_be_created_then_setup_redirects_to_login(self):
        response = self.client.get("/admin/setup")
        self.assertEqual(response.status_code, 200)
        with self.client.session_transaction() as browser_session:
            csrf_token = browser_session["_csrf_token"]
        response = self.client.post(
            "/admin/setup",
            data={
                "csrf_token": csrf_token,
                "username": "alphonce",
                "password": "secure admin password",
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/admin")
        self.assertIsNotNone(
            marketplace_database.get_admin_by_username("alphonce")
        )
        setup_again = self.client.get("/admin/setup")
        self.assertEqual(setup_again.status_code, 302)
        self.assertEqual(setup_again.headers["Location"], "/admin/login")

    def test_admin_can_log_in_with_hashed_password(self):
        marketplace_database.insert_admin(
            "admin",
            generate_password_hash("correct horse battery"),
        )

        self.client.get("/admin/login")
        with self.client.session_transaction() as browser_session:
            csrf_token = browser_session["_csrf_token"]
        response = self.client.post(
            "/admin/login",
            data={
                "csrf_token": csrf_token,
                "username": "Admin",
                "password": "correct horse battery",
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/admin")
        with self.client.session_transaction() as browser_session:
            self.assertEqual(browser_session["admin_user_id"], 1)
            self.assertEqual(browser_session["admin_username"], "admin")

    def test_admin_login_rejects_incorrect_password(self):
        marketplace_database.insert_admin(
            "admin",
            generate_password_hash("correct horse battery"),
        )

        self.client.get("/admin/login")
        with self.client.session_transaction() as browser_session:
            csrf_token = browser_session["_csrf_token"]
        response = self.client.post(
            "/admin/login",
            data={
                "csrf_token": csrf_token,
                "username": "admin",
                "password": "incorrect horse battery",
            },
        )

        self.assertEqual(response.status_code, 401)
        with self.client.session_transaction() as browser_session:
            self.assertNotIn("admin_user_id", browser_session)

    @patch.object(admin_setup, "sync_pending_to_mysql", return_value=0)
    @patch.object(admin_setup, "get_pending_mysql_sync_count", return_value=1)
    @patch(
        "create_admin.getpass.getpass",
        side_effect=["secure passphrase 123", "secure passphrase 123"],
    )
    def test_admin_setup_command_saves_account_to_sqlite(
        self,
        get_password,
        get_pending_count,
        sync_to_mysql,
    ):
        with patch("sys.argv", ["create_admin.py", "NewAdmin"]):
            result = admin_setup.main()

        self.assertEqual(result, 0)
        admin = marketplace_database.get_admin_by_username("newadmin")
        self.assertIsNotNone(admin)
        self.assertTrue(
            check_password_hash(admin["password_hash"], "secure passphrase 123")
        )
        self.assertEqual(marketplace_database.get_pending_mysql_sync_count(), 1)
        self.assertEqual(get_password.call_count, 2)
        get_pending_count.assert_called_once_with()
        sync_to_mysql.assert_called_once_with()

    @patch.object(marketplace, "get_admin_listings", return_value=[])
    @patch.object(marketplace, "get_pending_mysql_sync_count", return_value=0)
    def test_admin_dashboard_renders_for_logged_in_admin(
        self,
        get_pending_count,
        get_admin_listings,
    ):
        with self.client.session_transaction() as browser_session:
            browser_session["admin_user_id"] = 7
            browser_session["admin_username"] = "admin"

        response = self.client.get("/admin")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Matangazo ya hivi karibuni", response.data)
        self.assertIn(b"Maombi yote ya wateja", response.data)
        self.assertIn(b"Mteja Aliyeidhinishwa", response.data)
        self.assertIn(b"Imeidhinishwa", response.data)
        self.assertIn(b"Foleni ya MySQL haina mabadiliko yanayosubiri", response.data)
        get_admin_listings.assert_called_once_with()
        get_pending_count.assert_called_once_with()

    def test_admin_can_verify_and_approve_pending_customer(self):
        customer_id = marketplace_database.insert_customer(
            "pendingbuyer",
            generate_password_hash("pending buyer passphrase"),
            "Mteja Anayesubiri",
            "255712345678",
            "PAYMENT77",
        )
        with self.client.session_transaction() as browser_session:
            browser_session.clear()
            browser_session["admin_user_id"] = 7
            browser_session["admin_username"] = "admin"

        dashboard = self.client.get("/admin")
        self.assertIn(b"PAYMENT77", dashboard.data)
        self.assertIn(
            f"/admin/customers/{customer_id}/approve".encode(),
            dashboard.data,
        )
        with self.client.session_transaction() as browser_session:
            csrf_token = browser_session["_csrf_token"]
        response = self.client.post(
            f"/admin/customers/{customer_id}/approve",
            data={"csrf_token": csrf_token},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            marketplace_database.get_customer_by_username("pendingbuyer")["status"],
            "approved",
        )
        customer_client = marketplace.app.test_client()
        customer_client.get("/mteja/ingia")
        with customer_client.session_transaction() as browser_session:
            customer_csrf_token = browser_session["_csrf_token"]
        login_response = customer_client.post(
            "/mteja/ingia",
            data={
                "csrf_token": customer_csrf_token,
                "username": "pendingbuyer",
                "password": "pending buyer passphrase",
            },
        )
        self.assertEqual(login_response.headers["Location"], "/wanunuzi")
        self.assertEqual(customer_client.get("/wanunuzi").status_code, 200)

    def test_sqlite_changes_remain_queued_when_mysql_is_unavailable(self):
        marketplace_database.insert_listing(
            "Laptop Dell",
            "kompyuta",
            "Asha",
            "255712345678",
            Decimal("850000.00"),
            "Dar es Salaam",
            "Laptop nzuri",
        )

        with patch.object(
            marketplace_database,
            "get_mysql_connection",
            side_effect=mysql.connector.Error("MySQL is offline"),
        ):
            synced = marketplace_database.sync_pending_to_mysql()

        self.assertEqual(synced, 0)
        self.assertEqual(marketplace_database.get_pending_mysql_sync_count(), 1)
        self.assertEqual(len(marketplace_database.get_listings()), 1)

    def test_pending_sqlite_change_is_mirrored_to_mysql(self):
        marketplace_database.insert_listing(
            "Laptop Dell",
            "kompyuta",
            "Asha",
            "255712345678",
            Decimal("850000.00"),
            "Dar es Salaam",
            "Laptop nzuri",
        )
        mysql_connection = MagicMock()
        mysql_cursor = MagicMock()
        mysql_connection.cursor.return_value.__enter__.return_value = mysql_cursor

        with patch.object(
            marketplace_database,
            "get_mysql_connection",
            return_value=mysql_connection,
        ):
            synced = marketplace_database.sync_pending_to_mysql()

        self.assertEqual(synced, 1)
        self.assertEqual(marketplace_database.get_pending_mysql_sync_count(), 0)
        query, values = mysql_cursor.execute.call_args.args
        self.assertIn("ON DUPLICATE KEY UPDATE", query)
        self.assertEqual(values[0], 1)
        self.assertEqual(values[5], "850000.00")
        mysql_connection.commit.assert_called_once()
        mysql_connection.close.assert_called_once()

    def test_legacy_listing_outbox_sync_adds_empty_image_filename(self):
        marketplace_database.insert_listing(
            "Laptop Dell",
            "kompyuta",
            "Asha",
            "255712345678",
            Decimal("850000.00"),
            "Dar es Salaam",
            "Laptop nzuri",
        )
        connection = marketplace_database.get_sqlite_connection()
        try:
            event = connection.execute(
                "SELECT id, payload FROM mysql_sync_outbox WHERE entity = 'listings'"
            ).fetchone()
            payload = json.loads(event["payload"])
            payload.pop("image_filename")
            connection.execute(
                "UPDATE mysql_sync_outbox SET payload = ? WHERE id = ?",
                (json.dumps(payload), event["id"]),
            )
            connection.commit()
        finally:
            connection.close()

        mysql_connection = MagicMock()
        mysql_cursor = MagicMock()
        mysql_connection.cursor.return_value.__enter__.return_value = mysql_cursor
        with patch.object(
            marketplace_database,
            "get_mysql_connection",
            return_value=mysql_connection,
        ):
            synced = marketplace_database.sync_pending_to_mysql()

        self.assertEqual(synced, 1)
        query, values = mysql_cursor.execute.call_args.args
        self.assertIn("image_filename", query)
        self.assertIsNone(values[-1])


if __name__ == "__main__":
    unittest.main()
