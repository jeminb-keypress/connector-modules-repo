# kits_odoo_woocommerce_connector — AI Handover Document

> **Mandatory for future AI agents:** Read this file **and** `kits_odoo_base_connector/ai.md` before modifying this module. After every code change, append a dated changelog entry below. Never erase previous history.

---

## 1. Module purpose

Odoo 20 WooCommerce connector that syncs products, customers (import-only), sales orders, coupons, and inventory for one or more WooCommerce stores. Built as a **separate** addon under `custome/20.0/kits_odoo_woocommerce_connector` (sibling of the base connector — not nested inside it).

**Current version:** `20.0.1.32.0`. Depends on base `20.0.1.10.1` (Common Connector Library).

Owns concrete **`kits.woo.instance`** (connection UI, credentials, store settings). The base module has no instance model or connection menu.

Depends on `kits_odoo_base_connector` for the abstract instance mixin, HTTP client, sync jobs, logs, generic bindings, and helper mixins.

Inspired by Emipro / TeqStars WooCommerce apps for feature shape only — **no proprietary code copied**.

---

## 2. Architecture

```
kits_odoo_woocommerce_connector
    │
    ├─ kits.woo.instance                 (owns store; inherits base instance mixin + helpers)
    ├─ extends kits.connector.sync.job   (_run_woo_* handlers)
    ├─ kits.woo.customer.binding         (M2O → kits.woo.instance; soft-delete)
    ├─ kits.woo.customer.waiting         (queue for bulk import + customer webhooks)
    ├─ kits.woo.product.waiting          (queue for product import + product webhooks + deferred images)
    ├─ kits.woo.coupon.waiting           (queue for coupon import + coupon webhooks)
    ├─ kits.woo.product.field.mapping    (per-store extra Woo → Odoo field maps)
    ├─ kits.woo.webhook                  (per-topic remote webhook records + secrets)
    ├─ kits.woo.product.binding / variant.binding  (Products / Product Variants menus)
    ├─ kits.woo.category / tag / attribute / attribute.term  (connector-owned catalog)
    ├─ kits.woo.coupon                   (Product Coupons menu)
    ├─ services/woo_api.py               (REST helpers, pagination, 429 retry)
    ├─ controllers/woo_webhook.py        (public HMAC webhook endpoints)
    ├─ product.template / product.product / sale.order field extensions
    └─ crons: schedule jobs (15m); customer/product/coupon waiting (5m);
              product images (50m); daily auto product import (1d)
                 │
                 ▼
        kits_odoo_base_connector (mixin, jobs/logs/bindings via Reference, HTTP)
```

### Job types

| Job type | Handler | Purpose |
|----------|---------|---------|
| `woo_import_products` | `_run_woo_import_products` | Woo → Odoo: sync catalog, enqueue product waiting, process batch |
| `woo_export_products` | `_run_woo_export_products` | Odoo → Woo products |
| `woo_auto_import_products` | `_run_woo_auto_import_products` | Incremental daily product import (modified-after checkpoint) |
| `woo_process_product_waiting` | `_run_woo_process_product_waiting` | Drain draft + retryable failed product waiting rows (≤50/batch) |
| `woo_process_product_images` | `_run_woo_process_product_images` | Deferred image download for done waiting rows (≤100/run) |
| `woo_import_customers` | `_run_woo_import_customers` | Woo → Odoo: enqueue waiting list, then process |
| `woo_export_customers` | _(removed)_ | Legacy job type raises; customer export not supported |
| `woo_process_customer_waiting` | `_run_woo_process_customer_waiting` | Drain pending + retryable failed waiting rows (≤50/batch) |
| `woo_import_orders` | `_run_woo_import_orders` | Woo → confirmed sale orders |
| `woo_export_inventory` | `_run_woo_export_inventory` | Odoo stock (`free_qty` default or `qty_available`, location-scoped) → Woo stock |
| `woo_import_inventory` | `_run_woo_import_inventory` | Woo stock → Odoo `stock.quant` inventory reconciliation (auto-apply default or draft review, loop-safe) |
| `woo_webhook_customer` | `_run_woo_webhook_customer` | HMAC customer webhook → waiting list (create/update process in-job; delete immediate) |
| `woo_import_categories` | `_run_woo_import_categories` | Hierarchical category import |
| `woo_export_categories` | `_run_woo_export_categories` | Category export |
| `woo_import_tags` | `_run_woo_import_tags` | Tag import |
| `woo_import_attributes` | `_run_woo_import_attributes` | Attribute + term import with bindings |
| `woo_import_coupons` / `woo_export_coupons` | `_run_woo_*_coupons` | Coupon import (enqueue waiting + process), export, and update |
| `woo_process_coupon_waiting` | `_run_woo_process_coupon_waiting` | Drain draft + retryable failed coupon waiting rows (≤50/batch) |
| `woo_export_tags` | `_run_woo_export_tags` | Tag export and update |
| `woo_export_shipments` | `_run_woo_export_shipments` | Set Woo orders to completed after Odoo delivery |
| `woo_webhook_product` / `order` / `coupon` | `_run_woo_webhook_*` | Product/order immediate or queued; coupon create/update → waiting; delete immediate |

### Menus

The base module has no app menu. This module owns WooCommerce.

1. Dashboard (OWL client action `kits_woo_dashboard`)
2. Stores
3. Sale: Orders, Customers, **Customer Waiting List**, Customer Bindings, Refunds
4. **Product (seven connector-owned menus):**
   - Products → `kits.woo.product.binding`
   - Product Variants → `kits.woo.variant.binding`
   - Product Categories → `kits.woo.category`
   - Product Attributes → `kits.woo.attribute`
   - Product Attribute Terms → `kits.woo.attribute.term`
   - Product Tags → `kits.woo.tag`
   - Product Coupons → `kits.woo.coupon`
   - (also under Logs / Sale as applicable) Product Waiting List, Coupon Waiting List
5. Sync Operations (connector administrator)
6. Sync Jobs
7. Logs
8. Configuration: WooCommerce Settings → standard Odoo Settings app (`res.config.settings`, module `kits_odoo_woocommerce_connector`) with instance picker, Public Webhook URL / Rebuild, four webhook resource switches, global product import defaults (Use Sales Description, Odoo Weight Unit), and product scheduler enable/interval/user controls (connector administrator). Stores remain under the Stores menu; instance form Webhooks tab is operational only (Refresh + list/actions).

### Connector Dashboard (`20.0.1.14.8`)

Read-only operational overview. **Does not** change sync, auth, webhook, or mapping logic.

| Piece | Location |
|-------|----------|
| Data API | `kits.connector.instance.get_woo_dashboard_data` / `action_woo_dashboard_quick_action` in `models/kits_woo_dashboard.py` |
| UI | OWL client action tag `kits_woo_dashboard` — `static/src/dashboard/woo_dashboard.{js,xml,scss}` |
| Menu / action | `views/kits_woo_dashboard_views.xml`, menu sequence 5 |

**KPI / chart sources**

| Widget | Source |
|--------|--------|
| Connected Stores | Active `kits.connector.instance` (`platform_type=woocommerce`) |
| Customers | Active `kits.woo.customer.binding` count |
| Products | Distinct `product_tmpl_id` on active `kits.woo.product.binding` (no multi-store double count) |
| Orders | `sale.order` with `woo_order_id` + `woo_instance_id` in selected period (`date_order`) |
| Sync Success Rate / Status | `kits.connector.sync.job` done/failed in period; pending = draft/pending/running |
| Sync Overview | Daily counts of **done** jobs by type family (products / customers / orders) |
| Store Performance | Per-store bindings, orders in period, job success rate; scrollable card; View All → stores action |
| Top Products | Top 5 templates by summed `sale.order.line` qty on Woo orders in period |
| Pending Jobs | Pending/draft/running Woo jobs |
| Quick Actions | Existing wizard / `action_woo_export_products` / logs / stores actions |

Date ranges: Today, Last 7 / 30 / 90 days, Custom. Trends compare the previous equal-length period when data exists. No Recent Errors / sidebar.

There is no generic Bindings **menu**. The store form still has a base **Bindings** smart button: it opens `kits.connector.binding` for that store only (orders, categories, tags, attributes, coupons, refunds). Customer / product / variant links use their dedicated menus. There is no delivery-order menu. Orders are `sale.order` rows with `woo_order_id`. Customers are top-level contacts with `woo_is_store_customer`. Products are templates with `woo_instance_ids`. Sync Jobs and Logs open the base models filtered to `platform_type = woocommerce`.

---

## 3. File responsibilities

| Path | Responsibility |
|------|----------------|
| `__manifest__.py` | Version `20.0.1.30.0`. Depends: base connector, sale_management, sale_stock, stock, website_sale, delivery, payment, account |
| `models/kits_woo_catalog.py` | Connector-owned `kits.woo.category` / `tag` / `attribute` / `attribute.term` |
| `models/kits_woo_coupon_waiting.py` | Coupon waiting queue (import + create/update webhooks) |
| `views/kits_woo_catalog_views.xml` | List/form/search for catalog models + product/variant catalog actions |
| `services/woo_api.py` | WooCommerce REST facade (paginated lists, CRUD, 429 backoff) |
| `models/kits_connector_instance.py` | Woo fields, auth hooks, connection test, enqueue actions, schedule cron |
| `models/kits_connector_instance_image.py` | Main/gallery/variant image sync via `website_sale` `product.image`; export uploads via WP XML-RPC |
| `models/kits_woo_customer_binding.py` | Customer binding + `sync_state` (`synced`/`error`/`manual_review`/`deleted_remotely`) + `remote_modified_at` |
| `models/kits_woo_customer_waiting.py` | Customer waiting-list queue, enqueue/process (≤50/batch, auto-retry failed ≤3), cron, concurrency claim |
| `models/kits_woo_product_waiting.py` | Product waiting-list queue (draft/failed/done/cancelled), deferred images, cron, concurrency claim |
| `models/kits_woo_product_field_mapping.py` | Per-store extra Woo → Odoo template/variant field maps |
| `models/kits_woo_product_binding.py` | Product binding and variant binding |
| `models/kits_woo_binding_sync.py` | Shared sync state for product and variant bindings |
| `models/kits_woo_dashboard.py` | Read-only dashboard data API / quick actions |
| `models/kits_connector_instance_product.py` | Product import/export + waiting enqueue + weight/price/mapping |
| `models/kits_connector_instance_customer.py` | Customer import → waiting list (no export) + guest-safe order partner helper |
| `models/kits_connector_instance_order.py` | Order import, failure retry list, lines, shipping/discount, confirm; billing/shipping children |
| `models/kits_connector_instance_inventory.py` | Warehouse-scoped inventory export, including Export Stock From |
| `models/kits_connector_instance_mapping.py` | CSV/Excel product mapping. Links existing products only. |
| `models/account_move.py` | Refund in WooCommerce from a customer credit note |
| `models/kits_woo_webhook.py` | Per-topic webhook records; remote register/PUT rebuild; activate/stop/delete/refresh |
| `models/kits_connector_instance_webhook.py` | Four resource switches, Public Webhook URL, enable/pause/refresh/rebuild orchestration, processors |
| `controllers/woo_webhook.py` | Public HTTP `/kits_woo/webhook/<id>/<resource>` with per-webhook HMAC-SHA256 |
| `wizard/res_config_settings.py` | WooCommerce Settings: instance picker, Public Webhook URL, four switches |
| `models/kits_connector_sync_job.py` | `_run_woo_*` dispatch wrappers incl. waiting-list processor |
| `models/product_*.py` / `sale_order.py` / `res_partner.py` | UI/tracking fields (`woo_is_store_customer`, stored `woo_instance_ids` Connected Stores, Fetch, …) |
| `tests/` | Mocked API TransactionCase + HttpCase webhook + waiting-list coverage |
| `data/product_data.xml` | Shipping + discount service products |
| `data/ir_cron_data.xml` | Auto-schedule cron (15 min) |
| `data/ir_cron_customer_waiting.xml` | Process Customer Waiting List cron (5 min) |
| `views/kits_woocommerce_menus.xml` | WooCommerce app menu. See Menus above. |
| `views/kits_woo_customer_waiting_views.xml` | Waiting-list list/form/search/action |
| `views/*` | Store form, bindings, coupons, refunds, orders, products, customers, dashboard, sync wizard |
| `wizard/kits_woo_sync_wizard.py` | One Sync Operation wizard with 20 operations. Company defaults to the current company. Mapping runs immediately. Every other operation queues a job and opens Sync Jobs. |
| `wizard/kits_woo_customer_fetch.py` | Fetch one customer. Same company default as Sync Operation. |
| `wizard/kits_woo_wp_media_credentials.py` | Set WordPress media username/password into `config_json` |
| `static/description/icon.png` | Module icon |
| `ai.md` | This document |

---

## 4. Configuration (per store / instance)

Required for WooCommerce platform instances:

- **Store URL** → `base_url` (e.g. `https://shop.example`)
- **Consumer Key / Secret** → `woo_consumer_key` / `woo_consumer_secret` (manager group only)
- **Company**, optional **warehouse**, **pricelist**, **sales team**
- **Order statuses** CSV (default `processing,completed`)
- **Copy Product Images** (`woo_import_images`, default True) — deferred image job except order-driven imports
- **Copy Product Prices** (`woo_sync_price`, default True) into **Main Pricelist** (`woo_regular_pricelist_id`) and optional **Sale Pricelist** (`woo_sale_pricelist_id`)
- **Synchronize Weight** (`woo_sync_weight`, default True) with **WooCommerce Weight Unit** (`woo_weight_unit`) → global Odoo weight unit
- **Automatically Create Products** (`woo_create_products`, default **False**)
- **Default Product Category** (`woo_default_product_categ_id`) for newly created products without mapped categories
- **Extra Field Mapping** (`woo_product_field_mapping_ids`)
- **Match Products by SKU** / **Allow Unmapped Order Lines**
- **Auto Import Orders** / **Automatic Daily Product Import** (`woo_auto_import_products`) / **Auto Export Products** / **Auto Export Inventory**
- **Last Successful Product Import** (`woo_last_product_import`) — incremental checkpoint (advanced only after successful fetch+queue)
- Global Settings: **Use Sales Description**, **Odoo Weight Unit** (`kits_woo.*` config parameters)
- **Image export media upload** (optional): WordPress username/password stored as `config_json` keys `woo_wp_username` / `woo_wp_password` for WP XML-RPC `metaWeblog.newMediaObject`. Credentials tab shows them **read-only** (password masked as `********`). Managers set/update them via **Set WordPress Media Credentials** (`kits.woo.wp.media.credentials`). Raw `config_json` is not shown on the Woo store form.
- **Webhooks** — redesigned in `20.0.1.17.0`–`20.0.1.19.0`:
  - **Settings → WooCommerce** (connector admin): instance picker; **Public Webhook URL** + effective URL + warning + **Rebuild Webhook Delivery URLs**; four resource switches (product/customer/order/coupon). Save-diff only changed switches (enable → register/activate; disable → pause, never delete).
  - **Store form → Webhooks tab** (manager): operational only — help text, **Refresh Webhooks**, list with Activate / Stop / trash-icon Delete (`delete="0"` on list so no duplicate row-delete). No Delivery group / Rebuild / resource switches on this tab.
  - Four **stored** switches (default False): `woo_webhook_product_enabled`, `woo_webhook_customer_enabled`, `woo_webhook_order_enabled`, `woo_webhook_coupon_enabled` (+ non-stored `*_tmp` for Settings save-diff).
  - **Invariant:** stored switch = user intent; `kits.woo.webhook.status` = last known WooCommerce remote state (`active`/`paused`/`disabled`). Never infer one from the other (Woo can auto-disable after 5 failed deliveries).
  - One `kits.woo.webhook` row per `(instance, topic)` with its own secret (manager group field ACL), remote id, delivery URL, last delivery id/date, last error.
  - Topics: `*.created` / `*.updated` / `*.deleted` for product, customer, order, coupon (12 total). No invented `restored` topics.
  - `public_webhook_url` — optional per-store Public Webhook URL origin (no path/query/fragment). Empty → `get_base_url()` / `web.base.url`. Alias `woo_webhook_public_base_url` kept as related for compatibility.
  - Delivery URL via `_get_webhook_delivery_url(topic)`: `{base}/kits_woo/webhook/{instance_id}/{resource}`. New registration and enable/re-enable always use the effective URL; if local `delivery_url` differs from effective, enable **PUTs** via `_woo_register_remote()` (does not refresh-only). Rebuild action PUTs remotes; preserves id/secret; skips unchanged; local URL updates only after remote success.
  - Refresh Webhooks syncs remote status; 404 removes stale locals; missing remote id re-registers with saved secret. Refresh does **not** push a new public URL.
  - Incoming auth: resolve by `X-WC-Webhook-ID` → local record; topic + source host + active status; **HMAC-SHA256** of raw body with per-webhook secret vs `X-WC-Webhook-Signature` (Base64); delivery-id idempotency. Not REST consumer-key auth.
  - Store deactivate: DELETE remotes then locals (retain on failure + `last_error`); clear all four switches; disable auto sync flags. Reactivate does **not** recreate webhooks.
  - Legacy `woo_webhook_ids` / `woo_webhook_secret` / `woo_webhook_enabled` / `woo_resource_webhooks_enabled` kept for migration only.
  - **Production requires a public HTTPS Odoo URL** (or reverse proxy / tunnel).
  - **Multi-DB Odoo:** prefer `dbfilter` / `db_name` / single DB. Without a selected DB, Woo POSTs get HTML 404 before the controller runs. `?db=` alone may not select the DB on Odoo 20; `X-Odoo-Database` works but Woo cannot set custom headers. System param `kits_woo.webhook_db_allowlist` when using that header.
  - **Local WordPress caveat:** `wp_safe_remote_post` rejects `localhost`/`127.0.0.1` unless a small allow plugin is active (e.g. `hello.php` / `tools/kits-allow-local-odoo-webhooks.php` on each WP site used for testing).

### Credentials tab (Woo, manager-only)

1. **Connection** — Store Name, Platform (readonly), Base URL, Active  
2. **WooCommerce API** — Consumer Key / Secret (password widgets)  
3. **Extra Configuration** — read-only WP Username / Password display + **Set WordPress Media Credentials** button  

Not on Credentials (backend-managed or moved):

- **HTTP Timeout** — always `DEFAULT_TIMEOUT` (30s) via `_kits_get_timeout()` for Woo; field hidden  
- **API Version** — always `wc/v3` via `_woo_api_version_path()`; field hidden  
- **`config_json` / `notes`** — not shown on Woo form (`notes` field kept on base model; map-line notes unchanged)  
- **Last Connection Test / Last Error** — shown on **WooCommerce Sync Status** only  
- **`woo_url_mode`** — still written internally into `config_json` for HTTP path preference  

API base resolved as: `{base_url}/wp-json/wc/v3` (use the same host as WP `siteurl`, e.g. `localhost` not `127.0.0.1`, or OAuth signatures fail on HTTP).

Auth: HTTPS → Basic Auth; HTTP → OAuth 1.0a one-legged (`services/woo_oauth.py`). Secrets never logged.

---

## 5. Workflows

### Operations wizard

WooCommerce → Sync Operations opens `kits.woo.sync.wizard`. The store is required. The form shows only the fields for the selected operation.

| Operation | Fields shown | How it runs |
|-----------|--------------|-------------|
| Import Customers | none | Job `woo_import_customers` |
| Import Products | Import All, or Import New and Updated Only; Do Not Update Existing Products | Job `woo_import_products` |
| Import Specific Products | WooCommerce product ids | Job `woo_import_products` |
| Import Unshipped Orders | Date From, Date To | Job `woo_import_orders`. Statuses `pending`, `processing`, `on-hold` |
| Import Shipped Orders | Date From, Date To | Job `woo_import_orders`. Status `completed` |
| Import Cancelled Orders | none | Job `woo_import_orders`. Status `cancelled` |
| Import/Update Specific Orders | WooCommerce order ids | Job `woo_import_orders` |
| Import Categories | none | Job `woo_import_categories` |
| Import Tags | none | Job `woo_import_tags` |
| Import Attributes | none | Job `woo_import_attributes` |
| Import Coupons | none | Job `woo_import_coupons` |
| Map Products using CSV/Excel | mapping file | Immediate. No job |
| Export Shipment Information / Update Order Status | none | Job `woo_export_shipments` |
| Export Stock | Export Stock From | Job `woo_export_inventory` |
| Export Categories | none | Job `woo_export_categories`, `category_mode=export` |
| Update Categories | none | Job `woo_export_categories`, `category_mode=update` |
| Export Tags | none | Job `woo_export_tags`, `tag_mode=export` |
| Update Tags | none | Job `woo_export_tags`, `tag_mode=update` |
| Export Coupons | none | Job `woo_export_coupons`, `coupon_mode=export` |
| Update Coupons | none | Job `woo_export_coupons`, `coupon_mode=update` |

Import stock is not in the list. Product export stays on the product form and the product Action menu.

A queued operation opens WooCommerce → Sync Jobs for that job. If the same store, job type, and payload are already pending or running, that job is opened and a second job is not created. Failed jobs use the base retry limit and backoff. Mapping, publish, unpublish, remote cancel, tracking export, the single-order status button, and the credit-note refund run immediately and show a notification.

### Record buttons

- Product form and product list: Export to WooCommerce, Update from WooCommerce, Publish on WooCommerce, Unpublish on WooCommerce, **Store Notes** smart button (opens `kits.woo.product.binding` for that template). Publish and unpublish change the WooCommerce status on each selected store. They do not archive the Odoo product.
- Contact form (top-level, Connector Administrator):
  - **Fetch Customer** — enter a Woo customer id; shared matcher (binding → email reuse → create). Role must be `customer`.
  - **Update from WooCommerce** — only when an active customer binding exists. Queues import for that Woo id. Does **not** overwrite name, email, phone, or existing addresses; may add **missing** billing/shipping children and refresh binding sync metadata. Multi-store companies open a store picker.
- Sales order: Update Woo Status, Cancel in WooCommerce, Export Tracking. Cancel in WooCommerce does not cancel the Odoo order. Export Tracking writes the tracking meta and a customer note. It does not change the WooCommerce status.
- Customer credit note: Refund in WooCommerce. One remote refund per credit note. The amount cannot exceed the order total minus refunds already marked done. No second credit note is created. The WooCommerce call uses `api_refund` false.
- Store form: base smart buttons for Sync Jobs, Logs, and **Bindings** (`kits.connector.binding` only — not customer/product/variant dedicated bindings).

### Products import (`20.0.1.20.0`)
1. **Catalog first:** synchronize categories, tags, and attributes before product fetch.
2. Paginate `GET /products` (100/page). For variable products, fetch all variations and attach them before queueing; variation fetch failure fails that product (no incomplete import).
3. Enqueue each product onto `kits.woo.product.waiting` (dedupe by store + Woo product id for draft/failed). Process the queued batch via the waiting-list processor (≤50/run; cron every 5 minutes; auto job at 50 draft rows). Failed rows auto-retry up to 3 attempts, then stay failed for manual Retry.
4. `trash` / remote delete archives this store’s product binding and its variant bindings only. The Odoo template and variants stay. Restoration of an archived binding reactivates it and re-queues.
5. Validate before writing: only `simple`/`variable`; each variant needs its own SKU; duplicate SKUs fail; variable products need option definitions + variations. Savepoint per product.
6. Match order: variant binding (this store + variation id) → product binding (this store + same id for simple) → variant binding by SKU (this store) → exactly one Odoo `product.product` by SKU (company or shared). Ambiguous SKUs fail.
7. Matched products: do not rewrite Odoo name/description/SKU/barcode. Store-specific binding `title` / `description` / `description_short` are updated from Woo (last sync wins). Prices → configured pricelists when Copy Prices is on; weight converted Woo unit → Odoo unit when Synchronize Weight is on. Images deferred to the image job unless order-driven (`sync_images_now`).
8. No match: create only when Automatically Create Products is on (default off). Storable by default; virtual / all-virtual-variable → `service`. Default category + Use Sales Description mapping apply on create. Native name is taken from Woo on create; the store note is also filled. If a newly created variable product links zero variants, the new Odoo product is removed and the waiting row fails.
9. Extra field mappings apply after normal processing (soft-fail + log).
10. Images: waiting `image_state=pending` after successful product apply when Copy Images is on; separate cron/job every 50 minutes processes ≤100 done rows; hash skip; order import downloads images immediately.
11. Manual modes: Import All / New and Updated Only / Do Not Update Existing / Specific IDs. Daily auto import uses `woo_last_product_import` (first run: previous 30 days) and advances the checkpoint only after successful fetch+queue.
12. Product webhooks: accept known bindings (including archived) or published non-variation products; ignore unknown draft/unpublished and standalone variations; queue waiting list (batch at 50); delete archives bindings only.

### Product mapping

CSV and xlsx. The header needs a WooCommerce product id (`woo_id` or `woo_product_id`) and either `odoo_id` or `sku`. Every row is validated before any binding is written. Missing products, invalid ids, duplicate rows, ambiguous SKUs, and a Woo id or Odoo product already linked to something else are reported and not applied. Mapping does not create or delete products. A single-variant product also gets a variant binding with the same Woo id. A product with several variants is linked on the template only. The binding belongs to the store selected on the wizard.

### Products export
1. Templates that list this store on `woo_instance_ids` (drives computed `woo_sync_to_store`), or explicit `template_ids` (no silent mass fallback)
2. **Catalog prep once per store/job** (`_woo_prepare_catalog_for_product_export`, `20.0.1.29.0`): lock store row → sync remote categories/tags (safe upsert: external id first, pending slug only, never steal another row’s id; preserve parents when product payloads omit `parent`) → re-collect **assigned** cats/tags on those product notes (dedupe, expand parents) → export missing assigned categories parent-first → export missing assigned tags → per-product validation (SKU + missing parent/child names). Unrelated pending catalog rows are **not** exported. Skipped when `update_groups` excludes `basic_details`. Remote sync failure aborts the job; individual unresolved assignments fail only the affected product.
3. Map by **binding** for this store (update Woo id) else **create** on Woo and bind — export does **not** match Woo by SKU. `deleted` / `deleted_local` bindings are skipped unless the job has `allow_recreate` (selected Export / wizard IDs). Recreate first checks the old id; a 404 may create one new product and rebind. Scheduled cron sets `automatic` and never recreates. A 404 on an automatic update marks the binding deleted remote and does not create.
4. Push **store-specific** name/descriptions (from the product binding note, store language) plus price/SKU/attrs/tags/images; export variations for current Odoo variants only (**does not** delete orphan Woo variations). Empty store title falls back to the native product name in the store language — never a blank Woo title. Category/tag payload uses connector external IDs only; invalid/missing IDs **raise** (never silently omit).
5. Image export: upload bytes via WP XML-RPC then attach by media id (modern Woo rejects `data:` URIs); needs `config_json` WP credentials
6. **Not realtime:** Odoo product edits do not push until Export Products / scheduled job runs
7. Multi-store: one Odoo template can have **one binding per store** (different Woo product ids)
8. Optional job `payload.update_groups`: `basic_details` (name/descriptions/sku/cats/tags), `price`, `images`, `status`, `inventory`, `attributes`. Omit for full export. Publish/unpublish actions send status only.

### Category/tag resolution (`20.0.1.30.0`)
- Matching (same store only): Woo external id → pending slug → pending `(name, parent_id)` (never overwrite a different row that already owns that id). `_kits_norm_external_id` rejects `False`/`None`/`null` strings. Import sorts remote categories topologically (ancestors before descendants) and catches unique conflicts to update the owner.
- Product export (`basic_details`): when a product's store note has no `woo_category_ids` yet, its native `categ_id` chain is mapped to store-local `kits.woo.category` rows and attached (including pending rows), then catalog prep reconciles existing remote categories and exports missing assigned categories (+ ancestors, parent-first). Multiple assigned categories and multi-level hierarchies are supported. Unrelated pending catalog records stay untouched.
- Duplicate handling on export: `_woo_export_selected_categories` acquires the store row lock (`FOR UPDATE`), and `_woo_export_one_woo_category` reconciles WooCommerce `term_exists` conflicts safely (by `resource_id`, then `slug`, then `(name, parent)`) without stealing another category's ID or masking real API errors.
- Uniqueness: category `slug` is unique store-wide (`instance_id`); category `name` is unique per `(instance_id, parent_id)` so distinct branches may share leaf names.
- Waiting/webhook/order product paths reuse ensure helpers (no full catalog pull per row). Bulk product import still runs `_woo_sync_catalog_prerequisites` first.

### Store-specific product presentation (`20.0.1.26.0`)

- **Native `product.template` / `product.product`** remain the master for shared business data (internal name, SKU, weight, etc.).
- **`kits.woo.product.binding`** owns per-store presentation: `title`, `description`, `description_short` (all `translate=True`), plus existing cats/tags/prices/published. Independent per store.
- **`kits.woo.variant.binding.title`**: store-specific variant label (`translate=True`). WooCommerce REST **variations do not accept an independent `name` field**; export still sends parent product name + attributes/options. The title is stored for UI/import and is **not** sent as `name` on variation create/update.
- Store language: `kits.woo.instance.lang_id` selects which translated values are read/written on import/export.
- Prepare (`_woo_prepare_product_binding_for_store`): creates a pending binding (`external_id` empty) when linking a store; copies native name/descriptions only when store fields are empty.
- Import last-wins on the store note; never overwrites native name for matched products. Unexported local title changes log a clear warning before overwrite.
- Product binding list/form show store title beside native product; search by store title and native name; native product smart button **Store Notes**.

### Customers (import only — no Odoo→Woo customer export) — `20.0.1.15.2`
1. **Waiting list** (`kits.woo.customer.waiting`): bulk import and customer webhooks enqueue here first. Matching/partner writes run in the waiting-list processor. Sync job `woo_process_customer_waiting` (and a 5‑minute cron) process **pending** and **failed** rows eligible for retry. At 50 eligible pending rows a process job is enqueued. **Each process batch handles at most 50 rows**; leftovers stay pending and a follow-up process job is queued. Max **3** automatic attempts on failures, then `manual`. Ambiguous email matches go to `manual` immediately (never auto-retried). Manual **Retry** resets `attempt_count` to 0. Duplicate store+external id refreshes an open pending/failed/manual payload; a row already `processing` is **not** reset to pending (a follow-up pending row is created instead). Claim uses `FOR UPDATE SKIP LOCKED`.
2. **Matching** (shared by waiting list, Fetch, Update from WooCommerce, and order import): binding for this store + Woo id → else normalized email across company contacts → else create. Multiple email matches → `ambiguous` / manual review (never pick the first; order import raises and does **not** create another contact). On reuse: **never** overwrite name/email/phone or existing address children; only **add missing** billing/shipping children. No person name → skip.
3. **Role filter:** only WooCommerce users with role **`customer`** are imported (bulk API `role=customer`, Fetch, registered-customer order import, webhook create/update). Other roles are skipped and logged. Delete soft-deletes only when a customer binding already exists.
4. **Bindings** (`kits.woo.customer.binding`): store + external id + partner + `sync_state` (`synced` / `not_synced` / `error` / `manual_review` / `deleted_remotely`). Waiting-list failures mark binding `error`; ambiguous marks `manual_review` when a binding exists. Woo `customer.deleted` soft-deletes (`deleted_remotely`, `active=False`, timestamp) and keeps history; Odoo contact/addresses/orders/other stores untouched. Re-import reactivates the **same** binding. `remote_modified_at` stores the last applied Woo `date_modified`; older webhook/waiting events are skipped.
5. Billing/shipping are child contacts (`invoice` / `delivery`). Exact match includes name, street, street2, city, zip, state, country (+ phone on billing). Sales orders use those children for invoice/shipping addresses.
6. **Webhooks**: HMAC → waiting list. Create/update accept **role=`customer` only**. After enqueue, create/update **process that pending row in the same webhook job** (near-real-time); deletes process immediately via the waiting list when a binding exists. Cron is a safety net for leftovers and failed retries. `woo_webhook_ids` stays backend-only.
7. **Fetch Customer** — wizard by Woo id (shared matcher). **Update from WooCommerce** — linked contacts only; same non-overwrite rules as import reuse.
8. **Guests** (`customer_id` 0) never get customer bindings.
9. **Order import customer rule (`20.0.1.16.2`):** on a **new** order, import the registered customer only when no active binding exists yet (no duplicates). If the customer already exists, reuse the binding and do not update the contact. Re-importing an existing order never refreshes partner/addresses. Guest checkout still matches by billing email or creates a guest contact (no customer binding).
10. **Customer export is not supported.**
11. `woo_is_store_customer` follows **active** bindings only. `woo_sync_state` aggregates active bindings; when **all** bindings are `deleted_remotely`, status is **Deleted Remotely** (not Not Linked). Customers menu defaults to contacts with at least one Connected Store (`woo_instance_ids`).
12. **Connected Stores** (`res.partner.woo_instance_ids`): stored, read-only Many2many → `kits.woo.instance`, derived from **active** `kits.woo.customer.binding` rows (relation `res_partner_woo_instance_rel`). Source of truth remains the binding; the M2M is recomputed on binding create/write/unlink (including soft-delete). Connectors tab shows tags. WooCommerce → Customers search: filters **Has WooCommerce Store** / **No WooCommerce Store**, Group By **Connected Store**. Base Char `kits_connected_instance_names` remains for generic connector display only and is no longer shown on the Woo contact form.

### Orders import
1. Retry `woo_order_import_failures` by ID first, then paginate with `after=woo_last_order_sync`. A scoped wizard job does not retry the failure list and does not move the watermark.
2. Unshipped uses Woo statuses `pending`, `processing`, and `on-hold`. Shipped uses `completed`. Cancelled uses `cancelled`. Specific orders use the given Woo ids. Date From and Date To apply to shipped and unshipped imports.
3. An order that is already linked is updated in place: status, payment metadata, safe cancellation, and refunds. Confirmed lines are not rewritten.
4. A cancelled Woo order does not create an Odoo order. If one is already linked, it is cancelled only when it has no done delivery and no invoice. Otherwise the skip reason is logged on the order and in Logs.
5. Partner via `_woo_partner_from_order` (customer workflow unchanged). Map lines via binding/SKU; if unknown, fetch the Woo product + variations, import with immediate images, then resolve the variant. Fail with a clear error if import fails (unless Allow Unmapped Order Lines).
6. Shipping + discount + fee lines; tax-inclusive Woo clears Odoo line taxes
7. Bind order **before** `action_confirm()`; never invent invoices/payments/stock moves
8. A confirmed order’s delivery is a standard stock picking. Open it from the order’s Delivery button, or from Inventory → Operations → Deliveries. WooCommerce has no delivery menu.

### Shipment status
Export Shipment Information sets the WooCommerce order status to `completed` when the Odoo order is confirmed, every outgoing delivery is done, and the Woo status is not already completed, cancelled, refunded, failed, or trash. It does not write a tracking number. Export Tracking remains a separate button and only writes meta plus a customer note.

### Inventory export
1. Active `kits.woo.variant.binding` rows for this store whose state is not `deleted`. Woo stock is never imported.
2. Quantity comes from the variant binding rule: `odoo` uses `free_qty`, `fixed` uses `qty_sync_value`, `percentage` uses `free_qty * qty_sync_value / 100`. The warehouse context is the store warehouse. A job carrying an older `sync_version` is skipped.
3. Export Stock From limits the job to variants that have a done stock move on or after that date.
4. `PUT` uses the variant external id. A variation is updated when its external id differs from the parent product id. Never `POST` a new product. HTTP 404 archives the binding and stops recovery retries.
5. Stock-move completion enqueues each store independently. One store’s enqueue error does not stop the others.

### Categories, tags, attributes/terms, and coupons (`20.0.1.23.0`)

**Categories and tags are connector-side source of truth** for WooCommerce sync. Native Odoo `product.category` / `product.tag` are **not** created, updated, or used for product import/export category/tag payloads.

| Menu | Model | Native link |
|------|-------|-------------|
| Product Categories | `kits.woo.category` | optional legacy `odoo_category_id` only (unused by sync) |
| Product Tags | `kits.woo.tag` | optional legacy `odoo_tag_id` only (unused by sync) |
| Product Attributes | `kits.woo.attribute` | M2O → `product.attribute` (still required for variants) |
| Product Attribute Terms | `kits.woo.attribute.term` | M2O → `product.attribute.value` |
| Product Coupons | `kits.woo.coupon` | connector-owned; category restrictions resolve via `kits.woo.category` + text Woo IDs |

- Import upserts `(instance_id, external_id)` connector records only.
- Local create allowed without external id (`export_status=Not yet exported`).
- Edit of exported fields marks `Update Required` (no API call on save).
- **Export Selected** (list action) + Operations wizard export/update; category export is parent-first.
- Product bindings assign same-store `woo_category_ids` / `woo_tag_ids` (pending allowed; cross-store and deleted rejected; no quick-create). On product export (`basic_details`), empty `woo_category_ids` auto-maps the product's native `categ_id` chain into store-local `kits.woo.category` rows and reconciles/exports them parent-first.
- Product export builds Woo `categories` / `tags` from those M2Ms’ external IDs only.
- Duplicate slug validation is case-insensitive and store-scoped; category name uniqueness is case-insensitive per `(instance_id, parent_id)` (tag names remain store-scoped).

**Attributes / terms:** Sync-job import only (`woo_import_attributes`). **No waiting list / no webhooks** (Woo has no attribute topics). Match connector record + optional native attribute/value by name; per-term failures are logged without aborting siblings. Variable product import binds attributes when Woo payloads include attribute ids.

**Product Coupons + waiting list:**
- Import and `coupon.created` / `.updated` webhooks enqueue `kits.woo.coupon.waiting` (dedupe, ≤50/batch, 3 retries, store isolation), then process.
- Deletes process immediately (soft-delete binding; keep Odoo coupon).
- Cron `ir_cron_woo_coupon_waiting` every 5 minutes; job type `woo_process_coupon_waiting`.
- Export creates unlinked coupons; update writes linked ones. Unsupported restrictions still block export.
- Order import attaches coupon codes on discount lines when present.

### Monitoring / retries
- WooCommerce → Sync Jobs and WooCommerce → Logs. The base module has no menu.
- After Queue/Run on a background operation, Sync Jobs opens on that job.
- Failed jobs: reset/enqueue/run from the job form (retry limits + backoff)

---

## 6. External ID mapping conventions

| Odoo model | Binding model | External ID | Notes |
|------------|---------------|-------------|-------|
| `product.template` | `kits.woo.product.binding` | Woo product id | Store title and descriptions stay here. One binding per store. |
| `product.product` | `kits.woo.variant.binding` | Woo product id (simple) or variation id | Belongs to its product binding. Unique per store and external id, and per store and variant. |
| `res.partner` | `kits.woo.customer.binding` | Woo customer id | Partner, store, and external id only. One binding per store and partner. |
| `kits.woo.category` | `kits.woo.category` | Woo category id | Store-specific connector model (`external_id`, `parent_id`, optional `odoo_category_id`). Linked on product bindings via `woo_category_ids`. |
| `kits.woo.tag` / `kits.woo.attribute` | `kits.woo.tag` / `kits.woo.attribute` / `kits.woo.attribute.term` | Woo ids | Store-specific connector models. |
| `sale.order` | `kits.connector.binding` | Woo order id | Idempotency key. `sale.order.woo_order_id` is a stored copy. |
| `kits.woo.coupon` / refunds | `kits.connector.binding` | Woo ids | Generic binding. |

---

## 7. Security

- Reuses base connector User / Administrator groups
- Credentials: `groups='kits_odoo_base_connector.group_kits_connector_manager'` + `widget="password"`
- `kits.woo.customer.binding`, `kits.woo.product.binding`, and `kits.woo.variant.binding` have user read and manager create/write/unlink, with a company domain. Their menus are Customer Bindings under Sale, and Product Bindings and Variant Bindings under Product. `kits.connector.binding` has no WooCommerce menu.
- Company isolation also uses the base instance/job/log/binding rules and `check_company` on warehouse, pricelist, team, and the order store link.
- Never log consumer secrets / tokens

---

## 8. Implemented features status

| Feature | Status |
|---------|--------|
| Multi-store configuration | **Done** |
| REST API + pagination + 429 retry | **Done** |
| Product import (simple + variable, waiting list, SKU match, tags, barcode) | **Done** (`20.0.1.20.0`) |
| Product waiting list + deferred images + daily incremental import | **Done** (`20.0.1.20.0`) |
| Weight unit conversion + regular/sale pricelists + extra field mapping | **Done** (`20.0.1.20.0`) |
| Order import auto-fetches unknown products | **Done** (`20.0.1.20.0`) |
| Product export (attrs/tags/images) | **Done** |
| Image sync (main + multi gallery + variant; no video) | **Done** (`website_sale` required) |
| Dedicated customer import | **Done** (role=`customer` only; store + Woo id then email reuse; waiting list ≤50/batch; no customer export) |
| Separate customer, product, and variant bindings | **Done** (`20.0.1.13.0`) |
| Record-level customer Fetch / Update | **Done** (Export removed in `20.0.1.9.5`) |
| Customer Odoo→Woo export | **Removed** (`20.0.1.9.5`) |
| Order import + auto confirm + failure retry list | **Done** |
| Inventory export | **Done** (manual bulk + event-driven + cron recovery) |
| Manual + scheduled jobs | **Done** |
| Record-level Push/Pull (products) | **Done** |
| Operations wizard, 20 operations | **Done** (`20.0.1.14.1`). Import stock is not an operation. |
| Product mapping CSV/Excel | **Done**. Links existing products for the selected store. Accepts Odoo 20 `BinaryValue` uploads. |
| Publish / unpublish | **Done**. WooCommerce status only. Odoo `active` is unchanged. |
| Cancel order in WooCommerce | **Done**. Does not cancel the Odoo sales order. |
| Refund from Odoo credit note | **Done**. One WooCommerce refund per credit note. |
| Shipment status export | **Done**. Sets WooCommerce to completed. Separate from tracking export. |
| Tag export / update | **Done** |
| Category and coupon export / update | **Done**. Separate create and update modes. |
| Per-instance sync status | **Done** on product, variant, and customer bindings (`sync_state`). Orders, coupons, categories, tags, attributes, and refunds still use the generic binding. |
| Bindings / logs / retries | **Done**. Logs and jobs use the base models through WooCommerce menus. Customer, product, and variant bindings have their own menus. |
| Mocked TransactionCase tests (`kits_woo`) | **Done** (0 failed, 0 errors of **250** tests on `odoo-20`, 2026-12-21; includes Emipro-like category workflow `20.0.1.30.0`) |
| Live Woo E2E (products/customers/orders/images) | **Done** (see `LIVE_TEST_REPORT.md`) |
| Realtime push on every Odoo write | **Not in scope** (marks Not Synced; export via job/action) |
| Product gallery videos | **Not in scope** |
| Customer webhooks (HMAC) | **Done** |
| Product / order / coupon webhooks | **Done** (stock fields ignored on product webhooks) |
| Categories / tags / attributes dedicated sync | **Done** |
| Coupons import/export | **Done** (`kits.woo.coupon`) |
| Payment gateway + shipping method mappings | **Done** (no invented payments) |
| Order tracking export | **Done** |
| Refund → credit note (when invoice exists) | **Done** (`kits.woo.refund`; partial/multi-invoice; never invents payments) |
| Configurable Woo → Odoo tax maps | **Done** (`kits.woo.tax.map`; fallback modes documented) |
| Coupon product/category restrictions via bindings | **Done** (unmapped IDs block unsafe export) |
| Multi-DB webhook allowlist | **Done** (`kits_woo.webhook_db_allowlist` + `get_str`) |
| Woo → Odoo stock import | **Done** (`woo_import_inventory`, `import_stock` wizard op; reconciles via `stock.quant`, loop-safe, auto/webhook import off by default) |

---

## 9. Technical decisions

1. Separate module folder under `custome/20.0/` — does not live inside `kits_odoo_base_connector`.
2. Reuse base HTTP client; Woo API layer only adds pagination + rate-limit sleep.
3. Job handlers are thin; business logic lives on `kits.connector.instance`.
4. Order binding written before confirm to keep retries idempotent.
5. Unmapped order lines **fail the order by default** (`woo_allow_unmapped_order_lines=False`); optional fallback to `WOO_MISC`.
6. Depends on `sale_stock` so `sale.order.warehouse_id` is available.
7. Hard-depends on `website_sale` for native multi-image gallery (`product.image`); videos not synced.
8. Failed order IDs stored in `woo_order_import_failures` and retried by ID so date checkpoints cannot skip them.
9. Product sync is job-based; mapped field edits mark bindings Not Synced (no silent auto-push). Customer sync is import/webhook/fetch only (no customer export).
10. Woo cron method is overridden on instance; base module keeps a no-op stub for multi-DB cron safety.
11. Store-level product export only includes templates with this store in `woo_instance_ids` (or explicit `template_ids`). No 200-cap fallback.
12. Odoo is the stock source of truth. Deliveries/returns/adjustments enqueue targeted inventory export when `woo_auto_export_stock` is on. Cron recovers `not_synced`/`error` product bindings only. Order import confirms SOs and does not invent stock moves.
13. Remote Woo product deletion archives this store’s product and variant bindings and does not delete or archive Odoo products. A deleted remote variant archives only that variant binding and is not recreated automatically. Odoo `unlink` of a contact, template, or variant deletes the related dedicated bindings and does not call WooCommerce. There is no `deleted_local` tombstone on these three models, so a later import follows the normal match and `woo_create_products` rules.
14. Customers are Woo → Odoo only. Inventory is Odoo → Woo only. Product catalog sync stays bidirectional. One Odoo contact or product may have a separate binding per store. A store writes only its own binding.
15. Generic `kits.connector.binding` remains for orders, coupons, categories, tags, attributes, and refunds. `_woo_find_odoo` and `_woo_bind` route partners, templates, and variants to the dedicated models.

---

## 10. Known limitations / pending

- Variant matching on import can miss exotic attribute option naming mismatches.
- Tax mapping is minimal (uses Odoo product/fiscal defaults; Woo tax lines not fully mirrored).
- Coupon/fee lines beyond `discount_total` are not fully modeled.
- Customer export is not an operation. Stock import is not an operation.
- A product with several variants can be mapped to a WooCommerce product id. The file does not assign variation ids.
- A WooCommerce refund from a credit note is recorded with `api_refund` false, so the payment gateway is not charged again.
- Deleting an Odoo variant then exporting does **not** remove the Woo variation (orphan on Woo).
- Not every edge case has a dedicated test; see changelog testing notes.
- Image change detection still hash-based; partial gallery races can leave an extra `website_sale` row (pre-existing).
- Image export requires WP application/user credentials in `config_json` (XML-RPC); Woo REST alone cannot accept `data:` URIs on modern WP.
- `website_sale` Media gallery may auto-create an extra main-image gallery row on export round-trips (observed 3→4 once, then stable).
- Customer/product webhooks need public base URL + Register; without that, remote deletes do nothing in Odoo until manual sync.
- Odoo 20 base contacts have `phone` and no `mobile`. The customer binding does not store a mobile fallback.
- Billing company text is `res.partner.woo_company_name` on the main contact. Billing and shipping locations are child contacts. Guest order addresses still sit on the guest contact.
- Deleting an Odoo product removes its bindings. The next import can create a new product when Create Products Automatically is on and the SKU no longer matches.
- An archived remote product is skipped by export and stock jobs. A later import can find the inactive binding and reactivate it for the same external id.
- Bulk/scheduled product export does not recreate a remotely deleted product. Only an explicit selected export (`allow_recreate`) does, and only after the old id 404s.
- Stale webhook protection compares incoming `date_modified` / `date_modified_gmt` to the binding’s last applied time (`remote_modified_at` on customers; `external_data.date_modified` / `store_write_date` on products). Events without timestamps are not treated as stale.
- Archived Odoo contacts are excluded from email search, so a later import can create a second contact for the same email.
- Waiting-list JSON `payload` is hidden in the UI for non-managers but is not field-group restricted on the API.
- Customer audit suite (`20.0.1.15.1`) on `odoo20-connectors-woo-tests`: **0 failed, 0 error(s) of 128 tests**.
- Sync Operation and Fetch Customer set `company_id` to the current company in `default_get`. An empty company hides every store that belongs to a company, because `check_company` then keeps only records with no company.

### Pending

- [x] Live smoke-test against local WooCommerce (`odoo20-connectors` + `localhost/wordpress`)
- [x] TransactionCase tests for products/customers/orders (`--test-tags kits_woo`)
- [ ] Optional: map Woo taxes more precisely
- [ ] Optional: realtime product export-on-write for flagged products
- [ ] Optional: delete orphan Woo variations when Odoo variants are removed on export

---

## 11. Validation results

| Check | Result |
|-------|--------|
| Python `py_compile` | **Passed** |
| XML well-formedness + manifest data paths | **Passed** |
| Odoo `Manifest.for_addon` discovery | **Passed** |
| Import via `odoo.addons.kits_odoo_woocommerce_connector` | **Passed** |
| Live DB install / upgrade | **Passed** on `odoo20-connectors` through `20.0.1.13.4` |
| Live Woo API + browser sync | **Passed** 2026-10-29 for product/stock/wizard/UI. Menus, the customer list, the store dropdown, and Refunds under Sale were checked in the browser on 2026-11-02. |
| Automated `kits_woo` | **0 failed, 0 error(s) of 101 tests** on `odoo20-connectors-woo-tests` (2026-11-03, module `20.0.1.14.1`). Stats line counted 133 tests. |

---

## 12. Change log

### 2026-11-12 — Sync Status labels + group layout (`20.0.1.16.6`)

Sync Status page: two-column `Last Sync` / `Counts` groups (`col="2"`), full-width Order Import Failures below. Field labels cleaned (Products, Customers, Orders, … / Bound Products, Bound Customers, Imported Orders).

**Files:** `views/kits_connector_instance_views.xml`, `models/kits_connector_instance.py`, `models/kits_connector_instance_catalog.py`, `models/kits_connector_instance_coupon.py`, `__manifest__.py`, `ai.md`.

### 2026-11-12 — Sync Status page two-column layout (`20.0.1.16.5`)

WooCommerce Sync Status now uses one outer group with **Last Sync** and **Counts** side by side (same pattern as Settings). Order import failures sit in a full-width group below.

**Files:** `views/kits_connector_instance_views.xml`, `__manifest__.py`, `ai.md`.

### 2026-11-12 — Remove Connection group from Sync Status (`20.0.1.16.4`)

Removed the **Connection** group (`last_connection_test` / `last_error`) from the WooCommerce Sync Status page. Last Sync and Counts remain.

**Files:** `views/kits_connector_instance_views.xml`, `__manifest__.py`, `ai.md`.

### 2026-11-12 — Fix waiting-list cron `read_group` on Odoo 20 (`20.0.1.16.3`)

`_cron_process_customer_waiting` used legacy `read_group` without aggregates, which raises on Odoo 20 (`Aggregate method is mandatory`). Replaced with `search` + `mapped('instance_id')`.

**Local webhook note:** WooCommerce delivery to `http://127.0.0.1:2099/...` fails with `A valid URL was not provided` unless WordPress allows loopback (`reject_unsafe_urls=false` for `/kits_woo/webhook/`). Helper plugin: `tools/kits-allow-local-odoo-webhooks.php`.

**Files:** `models/kits_woo_customer_waiting.py`, `tools/kits-allow-local-odoo-webhooks.php`, `__manifest__.py`, `ai.md`.

### 2026-11-12 — Order import creates customer only when missing (`20.0.1.16.2`)

**Removed**

- Store flag **Want to Update Customer While Importing Order** (`woo_update_customer_on_order_import`) and its Settings UI.

**Behavior**

- New order import still resolves the partner; registered customers are imported only when no active binding exists.
- Existing active binding → reuse contact, no Woo customer fetch/update, no duplicate.
- Re-import of an already-linked order never refreshes partner or billing/shipping children.

**Files:** `models/kits_connector_instance.py`, `models/kits_connector_instance_customer.py`, `models/kits_connector_instance_order.py`, `views/kits_connector_instance_views.xml`, `tests/test_woo_customer_waiting.py`, `__manifest__.py`, `ai.md`.

### 2026-11-12 — Remove auto customer import cron (`20.0.1.16.1`)

**Removed**

- Store flag `woo_auto_import_customers` and its Settings UI.
- Scheduler loop in `_cron_woo_schedule_jobs` that enqueued `woo_import_customers`.

**Kept**

- Customer webhooks, waiting-list cron, manual Import Customers / Fetch / Sync wizard.
- Shared schedule cron still handles orders/products/stock.

### 2026-11-12 — Own `kits.woo.instance` + Base Common Library (`20.0.1.16.0`)

**Created / redesigned**

- Concrete `kits.woo.instance` (inherits base mixin + order/partner/product/stock/dashboard helpers).
- Primary Woo store list/form/search views (no longer inherit deleted Base instance views).
- `migrations/20.0.1.16.0/end-migrate.py` — copy Woo rows from legacy shared instance table (preserve IDs), remap mail/attachments/References.

**Modified**

- All former `_inherit = 'kits.connector.instance'` → `_inherit = 'kits.woo.instance'`.
- Dedicated M2Os stay on `kits.woo.instance`; shared jobs/logs/generic bindings use Reference strings.
- Dashboard job domains, coupon binding lookups, webhook/job searches updated for Reference.
- ACL for `kits.woo.instance`; cron `model_id` → `model_kits_woo_instance`.

**Validation**

- Upgrade + `--test-tags=/kits_odoo_woocommerce_connector` on `odoo20-connectors-woo-tests`: **0 failed, 0 error(s) of 128 tests**.

### 2026-10-27 — Initial WooCommerce connector module

**Created** (all under `custome/20.0/kits_odoo_woocommerce_connector/`)

- Module scaffold, manifest, icon
- `services/woo_api.py`
- Instance extensions: config, auth, product/order/inventory sync, cron scheduler
- Sync job handlers `_run_woo_*`
- `product.template` / `product.product` / `sale.order` fields
- Data: shipping/discount products + schedule cron
- Views/menus for WooCommerce stores and sync actions
- `ai.md`

**Modified**

- None inside `kits_odoo_base_connector` (intentionally untouched)

**Deleted**

- None

**Reason**

- Deliver MVP WooCommerce connector as an independent Odoo 20 module depending on the Kits base connector.

### 2026-10-27 — Syntax / discovery validation

**Modified**

- `ai.md` — recorded validation results
- `models/kits_connector_instance_product.py` — safer PTAV combination recordset for variant matching
- `models/kits_connector_instance_inventory.py` — safer stock qty int/float conversion

**Validation**

- `py_compile`, XML parse, manifest paths, Manifest discovery, and `odoo.addons` import all passed.
- No database install or live WooCommerce API test was run.

### 2026-10-27 — Install blocked by base selection_add (fixed in base)

**Bug**

- Installing this module failed with  
  `AssertionError: kits.connector.instance.platform_type: selection_add=[('woocommerce', 'WooCommerce')] on non-list selection '_selection_platform_type'`.

**Fix location**

- Fixed in dependency `kits_odoo_base_connector` by changing `platform_type` to a static selection list so `selection_add` is valid. This module’s `selection_add` code was already correct.

**Action for user**

- Upgrade/reinstall after updating the base module; retry WooCommerce module install.

### 2026-10-27 — Fix view xpath using @string

**Bug**

- Install failed: `View inheritance may not use attribute 'string' as a selector` on  
  `//group[@string='Credentials']`.

**Modified**

- `views/kits_connector_instance_views.xml` — xpath now targets `//group[@name='group_credentials']`; Woo groups given `name` attributes.
- Base module groups got matching `name=` anchors (see base `ai.md`).

**Action for user**

- Upgrade base connector if already installed, then retry WooCommerce install.

### 2026-10-27 — Odoo 20 standards compliance pass

**Modified**

- `__manifest__.py` — version `20.0.1.1.0`; category `Sales/Sales`; `application=False` (lives under Connectors app)
- `models/kits_connector_instance.py` — `_woo_get_warehouse()` with company fallback; order import/export inventory require resolvable warehouse; scheduled crons skip stores without warehouse
- `models/kits_connector_instance_order.py` — warehouse required before confirm (sale_stock `_check_warehouse`)
- `models/kits_connector_instance_inventory.py` — use `_woo_get_warehouse()` + `UserError`
- `models/kits_connector_instance_product.py` — Html vs Text field mapping (`description` Html, `description_sale` via `html2plaintext`)
- `models/product_product.py` — related field explicit `store=False`
- `views/kits_connector_instance_views.xml` — hide generic credentials for Woo; warehouse required when auto sync enabled; name-based xpaths only

**Decisions**

- Follow sale_stock rule: confirmed orders with goods need `warehouse_id`
- Prefer consumer key/secret UI over generic `api_key`/`api_secret` for Woo stores
- Connector is not a standalone app icon; menus stay under base Connectors

**Validation**

- `py_compile`, XML parse, no `@string` xpaths, no `<tree>`, no `_sql_constraints`/`name_get`, Manifest discovery, `odoo.addons` import: **Passed**
- Live DB upgrade/install in this agent environment: **Not executed** (Postgres cluster down here; user DB is available on their Odoo process)

**User action**

- Upgrade **Kits Odoo Base Connector** then **Kits Odoo WooCommerce Connector** (or reinstall Woo).

### 2026-10-27 — Fix WooCommerce HTTP 401 on connection test (localhost HTTP)

**Bug**

- Test Connection against `http://localhost/wordpress/...` returned  
  `HTTP 401 calling .../wp-json/wc/v3/products?...`  
  Cause: WooCommerce rejects HTTP Basic Auth on non-HTTPS sites; many local
  stacks also strip the `Authorization` header.

**Modified**

- `models/kits_connector_instance.py`
  - Added `_woo_get_credentials()`
  - `_kits_get_auth_headers` now always sends `consumer_key` / `consumer_secret`
    as query parameters (WooCommerce-supported method)
  - Still adds Basic Auth on HTTPS in addition to query params
  - Never logs secret values

**Decision**

- Follow official WooCommerce REST auth behavior: query-string auth for HTTP /
  header-stripping hosts; Basic Auth preferred extra on HTTPS.

**Validation**

- Syntax/import not re-run against live Woo in this step; user should retry
  **Test Connection** after upgrading/restarting the module code.

### 2026-10-27 — Harden Woo auth for localhost + password-field wipe

**Context**

- User confirmed Base URL is only `http://localhost/wordpress` and API keys are set.
- 401 means WordPress is reachable but rejected the credentials/auth method.

**Modified**

- `models/kits_connector_instance.py`
  - `write()` ignores empty credential values so password widgets do not wipe saved keys
  - `_woo_get_credentials()` reads with `sudo()`, strips whitespace
  - `_kits_test_connection()` returns a clearer 401 troubleshooting message

**User checklist**

1. Restart Odoo so query-string auth code is loaded
2. Re-paste Consumer Key + Secret and click Save (fields look blank after reload — normal)
3. Test Connection again

### 2026-10-27 — HTTP localhost uses rest_route (permalink-safe)

**Bug**

- Still HTTP 401 with correct-looking keys on `http://localhost/wordpress`.
- Common local cause: WordPress pretty permalinks / rewrite rules break `/wp-json/`
  and auth query params.

**Modified**

- `models/kits_connector_instance.py`
  - All Woo HTTP calls go through `_woo_http_request`
  - For `http://` stores: `{store}/?rest_route=/wc/v3/...&consumer_key&consumer_secret`
    (works without pretty permalinks)
  - For `https://` stores: standard `/wp-json/wc/v3/...` + Basic Auth + query params
  - Connection errors now include WooCommerce JSON `message`/`code` (never the secret)

**Security note**

- Do **not** paste Consumer Secrets into chat. The new error text is enough to diagnose.

**User action**

1. Restart Odoo
2. Re-paste keys + Save
3. Optional: WordPress → Settings → Permalinks → Post name → Save
4. Test Connection — if it still fails, send only the new **API message** line (not keys)

### 2026-10-27 — Fix woocommerce_rest_cannot_view on HTTP (auth skipped)

**Root cause**

- API message `woocommerce_rest_cannot_view: Sorry, you cannot list resources` with
  HTTP 401 usually means the request was treated as **anonymous**.
- WooCommerce only applies consumer-key authentication when `REQUEST_URI`
  contains `wp-json/wc/`.
- Our previous `?rest_route=/wc/v3/...` URLs did **not** include that path, so WC
  skipped API-key auth → permission check failed as guest.

**Modified**

- `models/kits_connector_instance.py`
  - HTTP calls now use `{store}/index.php/wp-json/wc/v3/...` first (path contains
    `wp-json/wc`), with query-string credentials + Basic Auth fallback
  - Also tries pretty `{store}/wp-json/wc/v3/...`
  - Remembers working mode in `config_json.woo_url_mode`

**Not a wrong Base URL** — auth plumbing was the issue. Keys may still need to
belong to Admin/Shop manager with Read/Write if the new URL still returns this
message after restart.

### 2026-10-27 — Implement OAuth 1.0a for plain HTTP stores

**Root cause (confirmed by WooCommerce docs)**

- On **HTTP**, WooCommerce rejects Basic Auth / `consumer_key` query auth.
- It requires **OAuth 1.0a one-legged** signing (`oauth_consumer_key`,
  `oauth_timestamp`, `oauth_nonce`, `oauth_signature_method`, `oauth_signature`).
- That is why `woocommerce_rest_cannot_view` persisted even with valid keys on
  `http://localhost/wordpress`.

**Created**

- `services/woo_oauth.py` — HMAC-SHA1 OAuth signer (no third-party dependency)

**Modified**

- `models/kits_connector_instance.py` — HTTP requests use OAuth; HTTPS keeps
  Basic Auth + query credentials
- `services/__init__.py` — import `woo_oauth`
- Connection error text explains HTTP vs HTTPS auth rules

**Validation**

- OAuth signer unit check + py_compile: **Passed**
- Live Test Connection must be retried by user after Odoo restart

**Do not paste Consumer Secrets into chat.**

### 2026-10-28 — Enhance products, images, customers, orders

**Decision**

- Image gallery option **A**: use `product.image` when `website_sale` is installed; otherwise main + variant images only. No hard `website_sale` dependency.
- Keep all business sync logic in `kits_odoo_woocommerce_connector` (base untouched).

**Created**

- `models/kits_connector_instance_image.py` — main/gallery/variant image import/export with hash skip
- `models/kits_connector_instance_customer.py` — dedicated customer import/export + guest-safe `_woo_partner_from_order`
- `tests/` — mocked product, customer, and order TransactionCase tests

**Modified**

- `services/woo_api.py` — customer CRUD endpoints
- `models/kits_connector_instance.py` — SKU match / unmapped-line / customer auto flags; failure-id helpers; hardened image download; customer actions + cron enqueue
- `models/kits_connector_instance_product.py` — binding→SKU→create matching; tags; barcode; status; image hooks; richer export
- `models/kits_connector_instance_order.py` — failure retry, stricter product mapping, billing address, fees, tax-inclusive policy, cancel/refund conflict notes
- `models/kits_connector_sync_job.py` — customer job handlers
- `models/sale_order.py` — `woo_sync_conflict`
- Views + `__manifest__.py` (20.0.1.2.0) + `models/__init__.py` + `ai.md`

**Validation**

- `python3 -m compileall` on the module: **Passed**
- XML well-formedness: **Passed**
- Odoo TransactionCase / module upgrade: **Not executed** (Postgres not running)
- Live WooCommerce API testing: **Not performed**

**Remaining limitations**

- Full Woo tax-rate → Odoo fiscal mapping still simplified
- Run `-u kits_odoo_woocommerce_connector` and `--test-tags kits_woo` when DB is available

### 2026-10-28 — Live E2E on `odoo20-connectors` + WordPress

**Results:** See `LIVE_TEST_REPORT.md`. Live Woo **YES**. Unit tests **11/11** on clean DB.

**Fixes during live run**

- `tax_id` → `tax_ids` on sale order lines (Odoo 20 rename) — order import blocker
- Product unit test mock iterators made re-usable for idempotent re-import

**Live evidence**

- Instances 3 & 4 connected to `http://localhost/wordpress` (not `127.0.0.1` — OAuth host must match WP siteurl)
- Seeded Woo products 71–76 (simple + Size S/M/L variable), customers 2–3, order 77
- Import/export products & customers OK; order 77 → confirmed `S00027`; re-import no duplicate
- Second physical WP store not created (no root/multisite); dual REST keys used as Store A/B

### 2026-10-28 — Hard-depend on `website_sale` for multi-image gallery

**Decision**

- Videos remain out of scope.
- Multi-image gallery requires native `product.image`; add `website_sale` to module `depends`.

**Modified**

- `__manifest__.py` — version `20.0.1.3.0`, depend on `website_sale`
- `models/kits_connector_instance_image.py` — docstring updated
- `ai.md` — dependency note

### 2026-10-28 — Image export via WP XML-RPC + BinaryValue handling

**Bugs found in live export of “Large Meeting Table”**

1. Modern WooCommerce rejects `data:` image URIs (`No URL Provided` / `esc_url_raw`).
2. Odoo 20 `image_1920` returns `BinaryValue` / `BinaryValueAttachment`, not a plain base64 string.

**Modified**

- `models/kits_connector_instance_image.py` — upload via `xmlrpc.php` `metaWeblog.newMediaObject`, attach by media id; BinaryValue-safe helpers
- `models/kits_connector_instance.py` — `_woo_download_image` returns base64 **str** for Image fields
- Instance `config_json` keys: `woo_wp_username` / `woo_wp_password`

**Live evidence**

- Odoo template **26** → Woo product **48** with image `.../uploads/2026/10/product-26-1.jpg`

### 2026-10-28 — Live variant + multi-image demos

**Tests**

- Variable product `cup123` (Woo **80**) → Odoo template **81**, variants `CUP123-S/M/L` (108–110)
- Multi-image demo Woo **92** ↔ Odoo template **86**: import gallery + export round-trip; reimport gallery stable
- Report artifacts: `/tmp/kits_cup123_import_result.json`, `/tmp/kits_demo_multi_image_test.json`, `LIVE_TEST_REPORT.md`

### 2026-10-29 — Cron AttributeError on DBs without Woo loaded

**Related base fix** (documented in `kits_odoo_base_connector/ai.md`)

- Cron `WooCommerce: Schedule Auto Sync Jobs` failed on `odoo20-connectors-woo-tests` with missing `_cron_woo_schedule_jobs`.
- Base module now provides a no-op stub; Woo module overrides with the real scheduler.

**Modified (woo)**

- `data/ir_cron_data.xml` — comment clarifying override/stub relationship
- `ai.md` — body sections refreshed (gallery hard-dep, job-based sync, live test status) + this changelog

### 2026-10-29 — ai.md completeness pass

**Modified**

- `ai.md` only — aligned workflows/status/decisions/limitations with current code; filled missing image-export and live-test changelog entries above.

### 2026-10-29 — Record-level sync, wizard, status, event-driven stock

**What changed**

- Depends on base `20.0.1.2.0` binding sync status.
- `models/product_template.py` / `product_product.py` — Export/Update actions, multi-store picker, mapped-field dirty marking, `woo_sync_state` summary.
- `wizard/kits_woo_sync_wizard.py` + `kits_woo_instance_picker.py` + views/security — Specific Operation (direction, entity, all/IDs/date) and store picker.
- `models/kits_connector_instance_product.py` — payload `woo_ids` / `modified_after` / `template_ids` / `sync_versions`; removed 200-product export fallback.
- `models/kits_connector_instance_order.py` / `customer.py` — ID and date filters via job payload.
- `models/kits_connector_instance_inventory.py` — targeted export, stale-version skip, 404 → binding error, pending-job merge.
- `models/stock_move.py` — `_action_done` enqueues targeted inventory when auto stock export is enabled.
- `models/kits_connector_instance.py` — Sync Operation action; cron inventory recovery (`recovery_only`).
- Views/menus for product actions and wizard; `__manifest__.py` `20.0.1.4.0`.
- `tests/test_woo_record_sync.py` — mapping, status, wizard, stock enqueue, stale jobs, order idempotency, access.

**Why**

- Users needed selected-record Push/Pull and filtered store operations, visible sync status, and stock updates driven by Odoo movements without full-store spam or double deductions.

**How it works**

- Record Push queues `woo_export_products` with `template_ids`. Pull requires a binding and queues `woo_import_products` with `woo_ids`.
- Wizard validates unsupported ops (order export, stock import) and queues the matching job type.
- Stock moves that finish call `_woo_enqueue_inventory_export`; versions prevent older jobs from overwriting newer edits. Cron only requeues dirty bindings when no inventory job is already pending.
- Order import still binds before confirm; retries do not create a second SO or invent stock moves.

**Impact**

- Compatible with existing bulk buttons. Export candidates without `woo_sync_to_store` are no longer silently included. Shopify unaffected. Base remains Woo-free aside from the pre-existing cron stub.

**Testing**

- `compileall` + XML parse: **Passed**.
- `-u kits_odoo_base_connector,kits_odoo_woocommerce_connector --test-tags kits_woo` on `odoo20-connectors-woo-tests`: **0 failed, 0 error(s) of 22 tests** (pre-live); later **23/23** after export sync-state regression test.
- Live Woo regression of the new UI paths: **See next changelog (2026-10-29 live browser pass)**.
- Untested vs full Section 8.1 list: concurrent job races under load, multi-company ACL matrix, full attribute-combination rewrite matrix, image-only hash edge cases beyond existing suite.

### 2026-10-29 — Live browser verification + export sync_state fix

**Bug found in live push**

- Product export job completed (`updated=1`) but template binding stayed `not_synced` because `_woo_export_one_template` re-bound only on **create**, not on **update**.

**Code fix**

- `models/kits_connector_instance_product.py` — after successful create/update, always `_woo_bind` the template (and remember remote images when present).
- `tests/test_woo_record_sync.py` — `test_export_update_marks_template_synced` (+ assert on selected export update path).
- `__manifest__.py` — version `20.0.1.4.1`.

**Live environment**

- Odoo `http://127.0.0.1:2099` DB `odoo20-connectors`; Woo `http://localhost/wordpress`.
- Test records: `product.template` **88** ↔ Woo **94** (instance **9**); variable Woo **95** ↔ template **90**; Store B instance **10** (no tmpl 88 binding).

**Observed results (browser + shell/API; not claimed without observation)**

| Scenario | Result |
|----------|--------|
| Dirty → Not Synced → Export job → Woo name | **Pass** after fix: binding/`woo_sync_state` **Synced**; Woo title matched Odoo |
| Woo edit → Pull into Odoo | **Pass**: name `Kits Live Push Test FROM WOO PULL` on both; UI status **Synced**, bindings **1** |
| Inventory adjust 21→25 + event job | **Pass**: job `reason=stock_move_done`; Woo qty **25** |
| Re-export same stock | **Pass**: Woo stayed **25** (absolute qty, no double deduct) |
| Delivery (−2) + return (+2) with `skip_sms` | **Pass**: Odoo/Woo **23** then **25**; jobs `stock_move_done` |
| Manual bulk inventory export | **Pass** (re-export / instance action path) |
| 15-min cron `_cron_woo_schedule_jobs` | **Pass** (callable; recovery enqueue path exercised) |
| Multi-store isolation | **Pass** for bindings: tmpl 88 only instance **9**. Store B same-WP create earlier hit SKU/400 — binding isolation still holds |
| Sync Operation wizard UI | **Pass**: Store/Direction/Operation/Filter + Queue Sync visible |
| Wizard validation (inventory import) | **Pass** (ValidationError) |
| Variant Woo 95 re-import ×2 | **Pass**: still **2** variants, no duplicates |
| UI: menus, Sync to Woo, Woo tab, Export/Update smart buttons (under More) | **Pass** in browser |
| WP admin product 94 | **Pass**: title + stock **25** after login |

**Automated**

- `-u kits_odoo_woocommerce_connector --test-tags=/kits_odoo_woocommerce_connector` on `odoo20-connectors-woo-tests`: **0 failed, 0 error(s) of 23 tests**.

**Blockers / notes**

- Completing deliveries via `button_validate` may open `confirm.stock.sms`; use context `skip_sms=True` or wizard `dont_send_sms` with `button_validate_picking_ids` context.
- Store B dual-create against the same WordPress catalog is limited by unique SKU; instance-specific bindings remain the isolation guarantee.
- Temporary WP admin password was set locally for UI login during this pass (not stored in this doc).

### 2026-10-29 — Customer sync: Fetch, controlled export, no cross-instance merge

**What changed**

- Depends on base `20.0.1.3.0` partner connected-instance fields.
- `models/res_partner.py` — `woo_sync_to_store` (default False), `woo_sync_state`, Export / Update /
  Fetch actions, dirty marking, selected-record enqueue with instance picker.
- `models/kits_connector_instance_customer.py` — import match is **binding-only** (never email/phone
  merge across or within stores for registered customers); export only `woo_sync_to_store` or
  explicit `partner_ids`; email-conflict create binds existing remote; `_woo_fetch_customer_by_id`.
- `wizard/kits_woo_customer_fetch.py` + picker `partner_ids` + partner views/security.
- `__manifest__.py` — `20.0.1.5.0`.
- `tests/test_woo_customer_sync.py` — multi-instance email isolation, re-fetch, export flag,
  selected IDs, retry/no-duplicate, email conflict bind, connected instances.

**Why**

- Align customer UX with product-style Push/Pull + Ksolves-style Fetch/Export workflow without
  copying Ksolves code; prevent accidental mass export and cross-store partner merges.

**How it works**

- Fetch wizard: store + Woo customer ID → update mapped partner or create a new one, then open it.
- Export: requires explicit selection / `woo_sync_to_store`; instance picker when multiple stores.
- Bindings remain the only map; retries update the same external ID.

**Testing**

- Automated: `-u kits_odoo_base_connector,kits_odoo_woocommerce_connector
  --test-tags=/kits_odoo_woocommerce_connector` on `odoo20-connectors-woo-tests` →
  **0 failed, 0 error(s) of 30 tests**.
- Live (`odoo20-connectors` + Woo): fetch Woo customer **4** → partner **77**, re-fetch same ID;
  export partner with flag → Woo **19**, retry `updated=1` / one binding; Connectors tab +
  Export/Update/Fetch buttons observed in browser on partner 77.
- **Not browser-clicked through** every wizard field combination in this pass (Fetch wizard opened
  via shell/`_woo_fetch_customer_by_id`; UI buttons verified present under More).

### 2026-10-29 — Customer webhooks (HMAC) + icon audit

**What changed**

- Depends on base `20.0.1.5.0` (`sync_state=deleted` / `_kits_mark_deleted_remote`).
- `models/kits_connector_instance_webhook.py` — per-instance webhook fields; register/unregister;
  HMAC-SHA256 verify (`X-WC-Webhook-Signature` = base64(HMAC-SHA256(raw_body, secret)));
  enqueue with delivery_id / body_hash idempotency + stale pending supersede; process
  created/updated via `_woo_import_one_customer` (binding-only, no email merge); deleted →
  mark binding Deleted Remote **without** deleting the Odoo partner.
- `controllers/woo_webhook.py` — public `POST|GET` `/kits_woo/webhook/<instance_id>/customers`
  (`csrf=False`, `auth=public`); GET probe for Woo delivery URL checks.
- `services/woo_api.py` — webhook CRUD; `models/kits_connector_sync_job.py` —
  `_run_woo_webhook_customer`; views: Customer Webhooks page + Register/Unregister header
  buttons; `__manifest__.py` `20.0.1.6.0`; controllers wired in `__init__.py`.
- Icons (Odoo 20 Material / `oi` data-icon, not Font Awesome): instance smart buttons already
  `checklist` / `article` / `link`; partner Fetch `manage_search`; Export `cloud_upload`;
  Update `sync_alt`; product Export/Update same. No `fa-*` left in either module’s views.

**Why**

- Match App Store connector UX (Ksolves/Webkul/Emipro shape only — no proprietary copy): near-real-time
  customer create/update/delete with secure verification, instance isolation, and soft-delete mappings.

**How it works**

1. Set Public Odoo Base URL → Register Customer Webhooks (writes Woo webhook IDs into `woo_webhook_ids`).
2. Woo POSTs signed JSON to the instance URL; Odoo verifies HMAC, enqueues `woo_webhook_customer`.
3. Job cron / Run Now applies import or soft-deletes the binding.
4. Existing Fetch/Export/`woo_sync_to_store`/cron/product/order paths unchanged.

**Setup (public HTTPS)**

- Production: expose Odoo over HTTPS; put that origin in `woo_webhook_public_base_url`.
- Dev: use a reachable non-blocked host. WordPress blocks loopback delivery URLs by default
  (`127.0.0.1` / `localhost` → `A valid URL was not provided`). Allow unsafe URLs for webhook
  POSTs locally, or use a tunnel. Odoo must be started with a DB filter (or equivalent) so
  public webhook routes resolve without `X-Odoo-Database`.
- Multi-database Odoo: configure `dbfilter` **or** ensure delivery includes `X-Odoo-Database`
  (Woo cannot set custom headers easily — prefer single DB / dbfilter in production).

**Testing**

- Automated on `odoo20-connectors-woo-tests`:
  `-u kits_odoo_base_connector,kits_odoo_woocommerce_connector --test-tags=/kits_odoo_woocommerce_connector`
  → **0 failed, 0 error(s) of 42 tests** (includes HttpCase signature reject/accept + GET probe,
  create/update/delete soft-delete, idempotency, supersede, register mock).
- Live `odoo20-connectors` + Woo `localhost/wordpress` (instance **9**):
  | Check | Result |
  |-------|--------|
  | Bad HMAC → 401 | **Pass** (with `X-Odoo-Database`) |
  | create/update → partner **81**, name Webhook Updated, binding synced | **Pass** |
  | Same `delivery_id` → one job | **Pass** |
  | delete → binding `deleted`, partner **81** still active | **Pass** |
  | Store B no binding for external 99001 | **Pass** |
  | Stale pending superseded | **Pass** |
  | Register Customer Webhooks on Woo (topics → webhook ids 1/2/3) | **Pass** |
  | Existing partner **77** / product tmpl **88** bindings still synced | **Pass** |
  | Browser: Customer Webhooks tab + Register button; smart icons `checklist`/`article`/`link`; partner More → `link`/`cloud_upload`/`sync_alt`/`manage_search`; product Export/Update icons | **Pass** (rendered `::before` / `data-icon` inspected) |

**Limitations**

- Without `dbfilter`/single DB, unauthenticated webhook POSTs to a multi-DB host return “No database is selected” unless the caller sends `X-Odoo-Database`.
- Live Woo→Odoo push of a real WP admin customer edit was not waited on beyond Register + simulated signed POSTs (HMAC path fully exercised).

### 2026-10-29 — Emipro-aligned expansion (catalog, coupons, maps, orders, webhooks)

**What changed (Woo `20.0.1.7.0`, base `20.0.1.6.0`)**

- **Catalog:** `kits_connector_instance_catalog.py` — hierarchical category import/export;
  tag import; attribute + term import with bindings (`product.attribute` /
  `product.attribute.value` external ids `attrId:termId`). Product
  `woo_catalog_visibility` / `woo_featured` import+export.
- **Coupons:** model `kits.woo.coupon` + import/export jobs; required-field validation;
  per-instance uniqueness on code; soft-delete via webhook.
- **Payment/shipping maps:** `kits.woo.payment.gateway.map`,
  `kits.woo.shipping.method.map`; fetch from Woo; applied on order import for
  `carrier_id` / shipping product override / payment method display. **Never** invents
  account payments or unpaid invoices.
- **Orders:** stores payment method fields; safer cancel for `failed`; unsupported status
  logging; refund sync creates credit notes **only** when a posted invoice exists
  (idempotent binding `account.move` / `refund:<id>`); tracking export to Woo meta + note.
- **Webhooks:** generalized `/kits_woo/webhook/<instance_id>/<resource>` for
  `products|orders|coupons|customers`; resource register/unregister; product webhooks
  **strip stock fields** (Odoo inventory SoT). Customer webhooks unchanged and non-conflicting.
- Wizard operations extended: categories/tags/attributes/coupons.
- Icons: tracking `local_shipping`; gateway/shipping fetch `payments` /
  `local_shipping`.
- Tests: `tests/test_woo_catalog_coupon_webhook.py` (+ HttpCase product webhook).

**Public HTTPS**

- Same requirement as customer webhooks: set `woo_webhook_public_base_url` to a URL
  WooCommerce can reach; prefer `dbfilter`/single DB in production.

**Testing**

- Automated on `odoo20-connectors-woo-tests`:
  `--test-tags=/kits_odoo_woocommerce_connector` → **0 failed, 0 error(s) of 53 tests**.
- Live `odoo20-connectors` + Woo (instance **9**): fetch payment gateways (bacs/cheque/cod),
  shipping methods (flat_rate/free_shipping/local_pickup/…), category import job
  `updated=1` **Pass**. Full live refund/credit-note and browser icon re-pass for every
  new button **not** re-executed in this segment (refund path covered by unit logic;
  prior icon pass still valid for shared Material icons).

**Known limitations** (superseded by 20.0.1.8.0 entry below where addressed)

- Attribute export wizard path not provided (import + product export cover variants).
- Live end-to-end Woo admin edit → webhook delivery for products/orders/coupons was not
  waited on in this pass (registration/HMAC/job paths covered by tests + prior customer live).

### 2026-10-30 — ai.md current-state reconciliation

**Version:** Woo `20.0.1.9.5` (docs only).

- Refreshed live sections (purpose, workflows, status, decisions, limitations) so they
  match code: customer import-only + bindings; product multi-store M2M + per-store
  bindings; no partner store M2M; webhook/variant delete behavior; removed stale
  “webhooks not implemented” / “partner export” notes. Historical changelog kept.

### 2026-10-30 — Remove customer export flow

**Version:** Woo `20.0.1.9.5`.

**What changed**

- Removed Odoo → Woo customer export (store button, partner Export action,
  `woo_sync_to_store` on partners, export helpers).
- Import / Fetch / Update-from-Woo / webhooks / order partner resolution unchanged.
- Sync wizard + legacy `woo_export_customers` jobs raise a clear error if used.

### 2026-10-29 — Revert customer match to Woo customer_id bindings

**Version:** Woo `20.0.1.9.4`.

**What changed**

- Reverted email-only matching (`20.0.1.9.2` / `20.0.1.9.3`).
- Customers map again via `kits.connector.binding` on Woo **customer id** per store.
- Same email on different stores (or unbound local contact) creates **separate** partners.
- Delete webhook marks binding `deleted` remote; partner kept.
- Removed partner `woo_instance_ids` M2M (products keep their own store M2M).

### 2026-10-29 — Customer match by email; no Woo customer id stored (reverted)

**Version:** Woo `20.0.1.9.3` — **reverted** in `20.0.1.9.4`.

### 2026-10-29 — Customer match by email (no duplicate partners) (reverted)

**Version:** Woo `20.0.1.9.2` — **reverted** in `20.0.1.9.4`.

### 2026-10-29 — WooCommerce submenu under Connectors

**Version:** Woo `20.0.1.9.1`.

- Added parent menu **Connectors → WooCommerce** (only when this module is installed).
- Nested under it: Stores, Sync Operation, Coupons, Refunds.
- Configuration → WooCommerce Stores shortcut kept for managers.

### 2026-10-29 — Product store selection (M2M) + auto product export cron

**Version:** Woo `20.0.1.9.0`.

**What changed**

- `product.template.woo_instance_ids` — Many2many of WooCommerce stores on the
  product **WooCommerce** tab. Export (manual, store Export Products, cron) only
  targets selected stores.
- `woo_sync_to_store` is now computed from whether any store is selected (checkbox
  OFF clears stores; ON with a single company store auto-selects it).
- Instance flag `woo_auto_export_products` — scheduled cron enqueues export for
  products that list that store and are new / not synced / error.
- Import from a store auto-adds that store to `woo_instance_ids`.
- Upgrade migration links existing template bindings into the M2M.

**How to use**

1. On the product → WooCommerce tab → select Store A and/or Store B.
2. Enable **Auto Export Products** on each store that should cron-export.
3. Manual Export / store Export Products only pushes to stores selected on the product.

### 2026-10-29 — Production fixes: tax maps, coupon bindings, refunds, DB allowlist

**Versions:** Woo `20.0.1.8.0`, base `20.0.1.7.0`.

**What changed**

- **Tax mapping** (`kits.woo.tax.map` + `kits_connector_instance_tax.py`):
  - Per-instance Woo rate id / class → existing `account.tax` (or Zero/Exempt).
  - Modes: `mapped` | `fallback_clear` (default, legacy-safe) | `fallback_product`.
  - Fetch rates from Woo (`GET /taxes`); never invents Odoo taxes.
  - Exact rate-id match only (no silent class fallback when Woo sends rate ids).
  - Tax total discrepancy logged on SO; totals never silently rewritten.
  - UI: instance **Tax Maps** tab + Fetch Tax Rates.
- **Coupon restrictions** (`kits.woo.coupon`):
  - M2M included/excluded products and categories via **this store’s** bindings.
  - Raw Woo ID text retained when unmapped/deleted so eligibility is never silently broadened.
  - Export blocked while `restriction_error` / unresolved IDs remain.
- **Refunds** (`kits.woo.refund`):
  - Stable per-instance `woo_refund_id`; states pending/review/done/skipped/error.
  - Partial + multi-invoice allocation; draft credit notes by default
    (`woo_auto_post_credit_notes` opt-in). No invented invoices/payments/stock returns.
  - Idempotent retries; menu **WooCommerce Refunds** + Retry Sync.
- **Webhook DB routing** (`controllers/woo_webhook.py`):
  - System parameter `kits_woo.webhook_db_allowlist` (comma-separated).
  - Uses Odoo 20 `ir.config_parameter.get_str` / `set_str`.
  - When set, active DB (and any `X-Odoo-Database`) must be allowlisted; mismatch → 403.
  - Prefer `dbfilter`/single DB; never trust arbitrary DB names; no secrets in logs.
- **Tests:** `tests/test_woo_tax_coupon_refund_webhook.py` (+ updates to coupon export test).

**Public HTTPS / multi-DB**

1. Set `woo_webhook_public_base_url` to a URL Woo can reach (tunnel for local Odoo).
2. Prefer `dbfilter` or single database in production.
3. If multi-DB + `X-Odoo-Database` is required, set
   `kits_woo.webhook_db_allowlist=<dbname1>,<dbname2>`.
4. Register resource webhooks (products/orders/coupons) separately from customers.
5. Point any HTTPS tunnel at the Odoo HTTP port (e.g. `:2099`), not an unrelated port.

**Live webhook verification procedure**

1. Expose Odoo: `ngrok http 2099` (or equivalent) → set Public Odoo Base URL.
2. Set allowlist if multi-DB: Settings → Technical → System Parameters.
3. On the store: Register Customer Webhooks + Register Catalog/Order/Coupon Webhooks.
4. Edit a product / order / coupon in WP admin; confirm Woo delivery + Odoo job done.
5. Confirm product webhook does **not** overwrite Odoo stock.
6. Delete remote coupon/product: binding → Deleted Remote; Odoo record remains.
7. Replay same Delivery-ID → one job (idempotent). Bad signature → 401.

**Testing**

- Automated `odoo20-connectors-woo-tests`:
  `--test-tags=/kits_odoo_woocommerce_connector` → **0 failed, 0 error(s) of 64 tests**.
- Live `odoo20-connectors`: module upgrade OK; tax fetch OK (0 Woo rates on store);
  HMAC sim `POST …/products` → 200 + job enqueued (with `X-Odoo-Database`).
- **Live Woo→Odoo product/order/coupon delivery: NOT verified** — blockers:
  - Public URL is loopback `http://127.0.0.1:2099`
  - Existing ngrok pointed at `:3586`, not Odoo `:2099`
  - Only customer webhooks registered on Woo for instance 9

**Remaining limitations**

- Attribute export wizard still absent.
- Compound/group Odoo taxes and complex fiscal-position rewrites are not auto-derived
  from Woo; administrators map concrete sales taxes.
- Partial refund line scaling uses quantity/price adjustment on draft credit notes;
  exotic multi-tax/multi-invoice edge cases may stay in **Needs Review**.
- Live product/order/coupon webhook E2E still needs a correct HTTPS tunnel + register.

### 2026-10-30 — Deletion, SKU ambiguity, stock isolation, import-only customer details

**Version:** Woo `20.0.1.10.0`, base `20.0.1.8.0`.

**What changed**

- Ambiguous SKU import logs and skips. Exactly one unbound SKU still links. No name matching.
- `trash` and `product.deleted` mark only that store deleted remote, including variant bindings, and remove that store from `woo_instance_ids`. The Odoo product stays active. Repeat events are idempotent.
- Odoo product/variant `unlink` sets `deleted_local` and does not call Woo delete. Automatic import does not recreate the product. Selected import/export may pass `allow_recreate`.
- Scheduled product export sends `automatic: true` and skips deleted bindings. A 404 during export marks deleted remote instead of creating a product.
- Stock export skips deleted bindings, reads the current free quantity, skips stale versions, and on 404 does not create a product. One store’s enqueue failure does not block the others. Field edits no longer flip deleted bindings back to not synced.
- Product webhooks ignore stock fields (unchanged) and skip a payload whose `date_modified` is older than the binding’s stored remote timestamp.
- Customer import stores phone, mobile meta (on the binding when `res.partner` has no `mobile` field), and billing company as a new parent contact per customer. Customer export remains unavailable.
- Refund success log no longer throws when a draft credit note has no name, so a completed refund is not stamped with a false order conflict.
- Cost, when Woo sends `cost` or cost meta (`_wc_cog_cost`, `_alg_wc_cog_cost`), is written to `standard_price`. Missing cost does not overwrite Odoo. Variation id and a short meta snapshot are stored on the binding.

**Tests (executed)**

- Database `odoo20-connectors-woo-tests`, `--test-tags=/kits_odoo_woocommerce_connector`:
  **0 failed, 0 error(s) of 72 tests** (2026-10-30).
- Not executed: live WooCommerce API, WP admin, or the browser on `odoo20-connectors`.

**Modified files**

- Base: `models/kits_connector_binding.py`, `views/kits_connector_binding_views.xml`, `__manifest__.py`, `ai.md`
- Woo: `models/kits_connector_instance.py`, `kits_connector_instance_product.py`, `kits_connector_instance_inventory.py`, `kits_connector_instance_customer.py`, `kits_connector_instance_webhook.py`, `kits_connector_instance_refund.py`, `stock_move.py`, `product_template.py`, `product_product.py`, `res_partner.py`, `wizard/kits_woo_sync_wizard.py`, `tests/test_woo_deletion_rules.py`, `tests/test_woo_record_sync.py`, `tests/__init__.py`, `__manifest__.py`, `ai.md`

### 2026-11-02 — Independent WooCommerce menu

**Version:** `20.0.1.12.0`.

**Hierarchy** (`views/kits_woocommerce_menus.xml`)

- WooCommerce
  - Stores
  - Sync Operations
  - Coupons
  - Refunds
  - Sync Jobs
  - Logs
  - Bindings
  - Configuration
    - WooCommerce Settings

**Shared versus platform UI**

- Jobs, logs, and bindings remain base models and base list/form/search views.
- This module adds `kits_woo_sync_job_action`, `kits_woo_log_action`, and `kits_woo_binding_action` with domain `platform_type = woocommerce`.
- Stores and WooCommerce Settings reuse `kits_woo_instance_action`.
- Groups are unchanged: connector user for the app and record menus, connector administrator for Sync Operations and Configuration.
- Installing this module does not restore the generic Connectors menu. Its upgrade calls `kits_remove_connector_app_menus` after the WooCommerce items have left that parent.

**Files**

- `__manifest__.py`
- `views/kits_woocommerce_menus.xml`
- `migrations/20.0.1.12.0/end-migrate.py`
- `ai.md`

### 2026-11-02 — Separate customer, product, and variant bindings

**Version:** `20.0.1.13.0`. Base module code was not changed.

**Models**

- `kits.woo.customer.binding`: `partner_id`, `instance_id`, `external_id`, `company_id`, `active`. Unique per store and external id, and per store and partner.
- `kits.woo.product.binding`: template, store, external product id, store title, short and long descriptions, product type, published, taxable, virtual, categories, tags, image URLs, variant counts, store dates, plus the shared sync fields.
- `kits.woo.variant.binding`: variant, parent product binding, store, external variant id, SKU, store title, URL, exists in store, manage stock, quantity rule (`odoo`, `fixed`, `percentage`), variant images, store dates, and the shared sync fields.
- `kits.woo.binding.sync` holds `sync_state`, `sync_error`, `sync_version`, `sync_date`, `active`, `exists_in_store`, and `external_data` for product and variant bindings only.

**Matching**

- Customers: store + external id, then case-insensitive email on top-level contacts, then create. No name skips the customer. Existing contact details and addresses are not overwritten. Billing and shipping are exact-matched child contacts.
- Products: store + external variation id, then store + SKU binding, then one Odoo variant by SKU. Create only when `woo_create_products` is on. Missing, duplicate, and option-less variable products fail before writes.

**Deletion**

- Woo customer deleted: unlink that store’s customer binding and keep the contact.
- Woo product deleted: archive the product binding and its variant bindings.
- Woo variant deleted: archive that variant binding and do not recreate it.
- Odoo contact, template, or variant deleted: delete the related dedicated bindings and do not call WooCommerce.

**Migration**

- `migrations/20.0.1.13.0/post-migrate.py` copies legacy generic bindings for `res.partner`, `product.template`, and `product.product` into the new models, then removes those generic rows. Orders, coupons, categories, tags, attributes, and refunds stay on `kits.connector.binding`.

**Tests (executed)**

- Database `odoo20-connectors-woo-tests`, `--test-tags=/kits_odoo_woocommerce_connector`, no live WooCommerce calls:
  **0 failed, 0 error(s) of 83 tests** (2026-11-02).
- The module stats line in the same run counted 109 tests. The result line is 83 tests, 0 failed, 0 errors.
- Live database `odoo20-connectors` was not upgraded.

**Files**

- New: `models/kits_woo_binding_sync.py`, `models/kits_woo_customer_binding.py`, `models/kits_woo_product_binding.py`, `views/kits_woo_binding_views.xml`, `migrations/20.0.1.13.0/post-migrate.py`, `tests/test_woo_separate_bindings.py`
- Modified: `__manifest__.py`, `models/__init__.py`, `security/ir.access.csv`, `views/kits_woocommerce_menus.xml`, `views/kits_connector_instance_views.xml`, `views/res_partner_views.xml`, instance customer/product/inventory/webhook/image/order/coupon models, `res_partner.py`, `product_template.py`, `product_product.py`, and the customer, product, deletion, record-sync, and catalog webhook tests.

### 2026-11-02 — Remove the generic Bindings menu

**Version:** `20.0.1.13.1`.

The WooCommerce **Bindings** menu and `kits_woo_binding_action` are removed. That screen listed `kits.connector.binding`, which no longer holds customers, products, or variants. Customer Bindings, Product Bindings, and Variant Bindings stay. Orders, categories, tags, attributes, coupons, and refunds still use the shared binding model; they are reached from their own records and menus.

### 2026-11-02 — Group Sale and Product menus

**Version:** `20.0.1.13.2`.

WooCommerce top menu order: Stores, Sale, Product, Sync Operations, Sync Jobs, Logs, then Coupons, Refunds, and Configuration.

Sale contains Orders, Customers, and Customer Bindings. Product contains Products, Product Bindings, and Variant Bindings. Orders are sale orders with a WooCommerce order id. Customers are top-level contacts that have a customer binding. Products are templates linked to a WooCommerce store.

### 2026-11-02 — Sync Operation store dropdown

**Version:** `20.0.1.13.3`.

The Sync Operation and Fetch Customer forms set their company to the current company before the store dropdown is opened. A store that belongs to that company is listed. The company is no longer derived only from a store that has not been selected yet.

### 2026-11-02 — Refunds under Sale

**Version:** `20.0.1.13.4`.

The Refunds menu is a child of Sale, after Customer Bindings. It is no longer a top-level WooCommerce item.

### 2026-11-02 — Handover document reconciled with 20.0.1.13.4

Docs only. No code change and no version bump.

The living sections now match the code: current menu tree, no generic Bindings menu, customer search operator `in` / `[True]`, product match through an existing product binding, Sync Operation and Fetch Customer company default, and deliveries as stock pickings with no WooCommerce menu. The validation table records the live upgrade through `20.0.1.13.4` and keeps the automated result at `20.0.1.13.0`.

### 2026-11-03 — Remaining sync operations

**Version:** `20.0.1.14.0`. Base module code was not changed.

**Wizard** (`kits.woo.sync.wizard`)

The store is always required. Only the fields for the selected operation are shown.

| Operation | Extra fields | Execution |
|-----------|--------------|-----------|
| Import Customers | none | queued `woo_import_customers` |
| Import Products | Import All or New and Updated Only, Do Not Update Existing | queued `woo_import_products` |
| Import Specific Products | WooCommerce product ids | queued `woo_import_products` |
| Import Unshipped Orders | Date From, Date To | queued `woo_import_orders`, statuses pending/processing/on-hold |
| Import Shipped Orders | Date From, Date To | queued `woo_import_orders`, status completed |
| Import Cancelled Orders | none | queued `woo_import_orders`, status cancelled |
| Import/Update Specific Orders | WooCommerce order ids | queued `woo_import_orders` |
| Import Categories / Tags / Attributes / Coupons | none | existing import jobs |
| Map Products using CSV/Excel | file | immediate, no job |
| Export Shipment Information / Update Order Status | none | queued `woo_export_shipments` |
| Export Stock | Export Stock From | queued `woo_export_inventory` |
| Export Categories / Update Categories | none | `woo_export_categories` with `category_mode` |
| Export Tags / Update Tags | none | `woo_export_tags` with `tag_mode` |
| Export Coupons / Update Coupons | none | `woo_export_coupons` with `coupon_mode` |

Import stock is not offered. Product export stays on the product form and the product list.

A queued run opens WooCommerce → Sync Jobs for that job. The same store, job type, and payload already pending or running opens that job and does not create another one. Failed jobs still use the base retry and backoff.

**Direct actions**

- Product form and list: Publish on WooCommerce, Unpublish on WooCommerce. The Odoo product stays active. Each selected store is logged.
- Sales order: Update Woo Status, and Cancel in WooCommerce. Cancellation does not cancel the Odoo order. Tracking export is unchanged and does not change the Woo status.
- Customer credit note: Refund in WooCommerce. One Woo refund per credit note. The amount cannot exceed the order total minus refunds already marked done. No second credit note is created.

**Mapping file**

Header needs `woo_id` or `woo_product_id`, and `odoo_id` or `sku`. CSV and xlsx are accepted. Rows are validated before any binding is written. Missing products, bad ids, duplicate rows, ambiguous SKUs, and conflicting bindings are reported. Products are not created or deleted. A single-variant product also gets a variant binding with the same Woo id. A multi-variant product is linked at the template only.

**Tests (executed)**

- Database `odoo20-connectors-woo-tests`, `--test-tags=/kits_odoo_woocommerce_connector`, no live WooCommerce calls:
  **0 failed, 0 error(s) of 90 tests** (2026-11-03).
- The module stats line in the same run counted 120 tests. The result line is 90 tests, 0 failed, 0 errors.
- Living sections 3, 5, 8, 10, and 11 describe this release. The historical changelog above is unchanged.

### 2026-11-03 — Wizard operations matrix testing (`20.0.1.14.1`)

**Version:** Woo `20.0.1.14.1`, base `20.0.1.9.1`.

**Bugs fixed during testing**

1. Product mapping through the Sync Operation wizard failed on Odoo 20 because Binary fields expose `BinaryValue` (raw bytes) while `_woo_parse_product_map` always base64-decoded. Fixed in `models/kits_connector_instance_mapping.py` (`_woo_mapping_file_bytes`).
2. HTTP error messages from `ConnectorHttpClient` included OAuth query strings (`oauth_consumer_key`, signature). Fixed in base `services/http_client.py` (`_safe_url_for_log`). Live DB still needs a restart/upgrade to pick up base `20.0.1.9.1`.

**Automated**

- Added `tests/test_woo_wizard_all_operations.py` covering all 20 wizard operations (payloads, validation, mocked import/export edge cases, mapping Binary upload, OAuth URL redaction).
- Suite on `odoo20-connectors-woo-tests`: **0 failed, 0 error(s) of 101 tests**.

**Live API (`odoo20-connectors` + `http://localhost/wordpress`, store id 1)**

Connection test passed. Wizard exposed 20 operations. Queued and ran jobs:

| Op | Job result |
|----|------------|
| Import Customers | done — reused=22 |
| Import Specific Products (111) | done — updated=1 |
| Import Products (new/updated + skip existing) | done — skipped=29, failed=19 (existing SKU/data quality issues on store catalog) |
| Import Categories / Tags / Attributes / Coupons | done |
| Import Unshipped Orders | done — created=2, failed=1 (unmapped SKU) |
| Import Shipped / Cancelled | done |
| Import Specific Orders (999999) | done — failed=1 HTTP 404 (expected) |
| Export Stock | done — updated=31 |
| Export/Update Categories, Tags, Coupons | done |
| Export Shipment | done — skipped=2 |
| Map Products (wizard Binary path) | **Blocked** on live until server reloads `20.0.1.14.1` |

**Files**

- `models/kits_connector_instance_mapping.py`
- `tests/test_woo_wizard_all_operations.py`
- `tests/__init__.py`
- `__manifest__.py`
- `ai.md`
- base: `services/http_client.py`, `__manifest__.py`, `ai.md`

### 2026-11-04 — Slim store form header buttons (`20.0.1.14.2`)

**Version:** `20.0.1.14.2`.

Removed store-form header buttons that duplicate Sync Operation: Import Products, Import Orders, Import Customers, Export Inventory, Import Categories, Import Attributes, Import Coupons, Export Coupons.

Kept: Sync Operation, Export Products (not in the wizard), and the four webhook register/unregister buttons. Payment/shipping/tax fetch buttons on the map tabs are unchanged.

**Files:** `views/kits_connector_instance_views.xml`, `__manifest__.py`, `ai.md`.

### 2026-11-04 — Export variable detection (`20.0.1.14.3`)

**Version:** `20.0.1.14.3`.

Product export treated any template with `attribute_line_ids` as WooCommerce `variable`, then posted empty variations for single-variant / `no_variant` products. WooCommerce answered HTTP 400 (seen on Corner Desk Left/Right Sit).

Fix: `_woo_template_is_variable` requires more than one Odoo variant that carries attribute values. Attribute lines alone stay `simple`.

**Files:** `models/kits_connector_instance_product.py`, `tests/test_woo_product_sync.py`, `__manifest__.py`, `ai.md`.

### 2026-11-04 — Store form layout (`20.0.1.14.4`)

**Version:** `20.0.1.14.4`.

WooCommerce store form main sheet shows the name plus Store group: company, warehouse, store timezone, language. Connection URL/timeout/active, consumer key/secret, API version, `config_json`, and notes move to the **Credentials** notebook page. Catalog/pricing and order automation flags move to **WooCommerce Settings**. Added fields `woo_timezone` and `lang_id`.

**Files:** `models/kits_connector_instance.py`, `views/kits_connector_instance_views.xml`, `__manifest__.py`, `ai.md`.

### 2026-11-04 — Store overview field width (`20.0.1.14.5`)

**Version:** `20.0.1.14.5`.

Removed the nested inner `<group>` under Store so company/warehouse/timezone/language use normal full label+value width instead of a half-column.

**Files:** `views/kits_connector_instance_views.xml`, `__manifest__.py`, `ai.md`.

### 2026-11-04 — Store overview full-width fix (`20.0.1.14.6`)

**Version:** `20.0.1.14.6`.

Store overview was still `col-lg-6` because it was inserted inside the base Connection/Credentials outer `<group>`. Hide that outer block for WooCommerce and place `group_woo_overview` as a sheet-level sibling so inputs use full sheet width.

**Files:** `views/kits_connector_instance_views.xml`, `__manifest__.py`, `ai.md`.

### 2026-11-04 — Simplify Credentials + WP media wizard (`20.0.1.14.7`)

**Version:** `20.0.1.14.7`.

Credentials tab now: Connection (name, platform, base URL, active), WooCommerce API (consumer key/secret), Extra Configuration (read-only WP username + masked password + **Set WordPress Media Credentials** wizard). Removed from Credentials UI: timeout, API version, raw `config_json`, notes, last connection test/error. Last connection fields move to Sync Status. Timeout forced to `DEFAULT_TIMEOUT`; API path forced to `wc/v3`. WP credentials still stored in `config_json` (`woo_wp_username` / `woo_wp_password`).

**Files:** `models/kits_connector_instance.py`, `models/kits_connector_instance_image.py`, `wizard/kits_woo_wp_media_credentials.py`, `views/kits_connector_instance_views.xml`, `views/kits_woo_wp_media_credentials_views.xml`, `security/ir.access.csv`, `tests/test_woo_wp_media_credentials.py`, `__manifest__.py`, `ai.md`.

### 2026-11-04 — WooCommerce Connector Dashboard (`20.0.1.14.8`)

**Version:** `20.0.1.14.8`.

Added read-only OWL dashboard (client action `kits_woo_dashboard`) with KPIs, sync overview chart, scrollable store performance, sync status donut, top products, pending jobs, and quick actions that call existing operations. Backend: `models/kits_woo_dashboard.py`. No changes to sync/auth/webhook business logic.

**Files:** `models/kits_woo_dashboard.py`, `static/src/dashboard/*`, `views/kits_woo_dashboard_views.xml`, `views/kits_woocommerce_menus.xml`, `tests/test_woo_dashboard.py`, `__manifest__.py`, `ai.md`.

### 2026-11-04 — Customer waiting list + soft delete (`20.0.1.15.0`)

**Version:** `20.0.1.15.0`.

Customer sync now stages through `kits.woo.customer.waiting` (bulk import + webhooks). Process via sync job `woo_process_customer_waiting`, 5-minute cron, manual actions, and auto-trigger at 50 pending. Bindings soft-delete as `deleted_remotely`. Email matching normalizes and flags ambiguity. Orders use billing/shipping child contacts. Order import creates the customer only when missing (no update/duplicate on existing). Webhooks accept role `customer` only (bulk still `role=all`). Export remains unsupported.

**Files:** `models/kits_woo_customer_waiting.py`, `models/kits_woo_customer_binding.py`, `models/kits_connector_instance_customer.py`, `models/kits_connector_instance_webhook.py`, `models/kits_connector_instance_order.py`, `models/kits_connector_instance.py`, `models/kits_connector_sync_job.py`, views/menus/security/cron/migration, `tests/test_woo_customer_waiting.py` (+ updated customer tests), `ai.md`.

### 2026-11-04 — Live webhook verification + ops notes (`20.0.1.15.0`, docs)

**Version:** unchanged `20.0.1.15.0` (documentation / ops handover only).

Live check on `odoo20-connectors` + WP `http://localhost/wordpress` (Local WooCommerce instance **1**):

| Check | Result |
|-------|--------|
| Bulk import → waiting list → bindings synced | **Pass** (23+ customers; job result `queued` / `done`) |
| Customer export blocked | **Pass** |
| Soft-delete binding state `deleted_remotely` | **Pass** (model + UI filter) |
| `customer.created` webhook → waiting list → partner + binding | **Pass** (e.g. Woo ID 26 → partner **Nisha Live Webhook**, binding Synced) |
| Webhook create/update processes pending row in webhook job | **Pass** (near-real-time; cron is backup) |

**Ops findings (local):**

1. Odoo public webhook routes need a selected DB — use `--db-filter='^odoo20-connectors$'` (or conf `dbfilter`). Without it, GET/POST returns HTML 404 (“No database is selected…”).
2. Stale registry / old debug session can omit controller routes until Odoo restart.
3. WordPress rejects webhook delivery to `127.0.0.1`/`localhost` unless `reject_unsafe_urls` is disabled for those requests. After allowing local delivery, Woo POSTed successfully (`200 {"status":"accepted"}`).
4. Prefer `woo_webhook_public_base_url=http://127.0.0.1:2099` (or tunnel) pointing at **Odoo**, not `http://localhost/wordpress/...` — no kits WP reverse-proxy plugin is installed here.
5. Disable leftover webhooks aimed at old instance IDs (e.g. instance **9**) so only the connected store receives events.
6. Re-register customer webhooks after changing public base URL so Woo delivery URL + HMAC secret stay aligned.

**Files:** `ai.md` (this entry + header/architecture/menus/job/webhook setup sync to `20.0.1.15.0`).

### 2026-11-05 — Hide Registered Topics from webhook UI (`20.0.1.15.2`)

**Version:** `20.0.1.15.2`.

Removed the **Registered Topics** (`woo_webhook_ids`) JSON display from the store Webhooks page. The field remains on the model and is still written/read by Register and Unregister actions only (backend bookkeeping).

**Files:** `views/kits_connector_instance_views.xml`, `__manifest__.py`, `ai.md`.

### 2026-11-05 — ai.md live-section reconciliation (`20.0.1.15.2`, docs)

**Version:** unchanged `20.0.1.15.2` (documentation only).

Refreshed live sections so they match current code and recent Q&A:

- Customers section tagged `20.0.1.15.2`; non-overwrite / missing-address rules; Fetch vs Update from WooCommerce.
- Webhooks: `woo_webhook_ids` backend-only (not on form).
- Store **Bindings** smart button = generic `kits.connector.binding` only; dedicated customer/product/variant menus unchanged.
- Record buttons and known limitations updated (stale timestamps, archived email search, waiting-list payload ACL, 128-test audit run).

**Files:** `ai.md`.

### 2026-11-05 — Customer audit improvements (`20.0.1.15.1`)

**Version:** `20.0.1.15.1`.

Implemented the 10 customer-audit follow-ups:

1. Auto-retry failed waiting rows (cron + process job) up to 3 attempts, then `manual`; ambiguous stays manual; Retry resets `attempt_count`.
2. Order import uses the same matcher; ambiguous email raises and does not create a duplicate contact.
3. Role `customer` enforced on bulk import, Fetch, registered order import, and webhook create/update; deletes only when a binding exists.
4. Hard cap of 50 rows per waiting-list process batch (bulk import no longer drains the whole queue).
5. Delete → reimport restores the same binding (covered by test).
6. Tests for order-import customer create-only-when-missing (flag removed in `20.0.1.16.2`).
7. `remote_modified_at` on customer bindings; older webhook/waiting events skipped.
8. Fetch wizard help corrected; partner `woo_sync_state` shows Deleted Remotely when all bindings are soft-deleted.
9. Binding `error` / `manual_review` states wired from waiting-list failures / ambiguity.
10. Processing rows locked via SQL claim; enqueue never resets `processing` → `pending`.

**Files:** `models/kits_woo_customer_waiting.py`, `models/kits_woo_customer_binding.py`, `models/kits_connector_instance_customer.py`, `models/kits_connector_instance_webhook.py`, `models/kits_connector_instance.py`, `models/res_partner.py`, `wizard/kits_woo_customer_fetch.py`, views, `tests/test_woo_customer_waiting.py` (+ role on sync/webhook fixtures), `__manifest__.py`, `ai.md`.

**Remaining limitations:** archived contacts are still excluded from email search; waiting-list JSON payload ACL is UI-only; guest orders with no email still create unbound contacts.

### 2026-11-12 — Webhook management redesign (`20.0.1.17.0`)

**Version:** `20.0.1.17.0`.

Replaced shared JSON webhook tracking + Register/Unregister header buttons with a full per-topic management system.

**Model `kits.woo.webhook`:** name, instance (cascade), company, topic, remote `webhook_id`, status (`active`/`paused`/`disabled`), delivery_url, per-webhook secret (manager ACL), last_delivery_id/date, last_error, active. Unique `(instance_id, topic)`.

**Instance switches:** four stored booleans (default False) + non-stored `*_tmp` fields on the Webhooks tab. Save diffs only changed resources; stored switch updates only after full resource success. Partial topic success keeps siblings, leaves switch off, logs + sticky bus notification (no raise, to avoid rolling back successes).

**Orchestration:** enable = refresh resource → activate existing / register missing; disable = PUT paused (retain locals); Refresh button + pre-switch refresh; Activate/Stop/Delete per record; deactivate deletes remotes then locals (retain on failure), clears switches + auto jobs; reactivate does not recreate.

**Incoming security:** resolve by `X-WC-Webhook-ID` → local record; verify topic, source host vs store URL, active status, per-webhook HMAC-SHA256 Base64 signature (`hmac.compare_digest`); delivery-id idempotency; DB allowlist preserved. Unknown remote ID with header present → 401 (no topic-only fallback).

**Migration:** `migrations/20.0.1.17.0/end-migrate.py` copies `woo_webhook_ids` + shared secret into webhook rows, best-effort remote status GET, initializes four switches from legacy flags/topics. Legacy fields retained.

**Processing:** existing customer waiting-list, product (stock stripped), order, coupon processors unchanged.

**Tests:** `tests/test_woo_webhook_management.py` + updated customer/catalog/allowlist HTTP fixtures. Suite on `odoo20-connectors-woo-tests`: **0 failed, 0 error(s) of 149 tests**.

**WooCommerce API limits:** no standard `restored` topics; Woo may auto-disable after five failed deliveries; disabled remotes are reactivated via PUT when supported (never duplicate-created).

**Files created:** `models/kits_woo_webhook.py`, `views/kits_woo_webhook_views.xml`, `migrations/20.0.1.17.0/end-migrate.py`, `tests/test_woo_webhook_management.py`.

**Files modified:** `models/kits_connector_instance_webhook.py`, `controllers/woo_webhook.py`, `models/__init__.py`, `security/ir.access.csv`, `views/kits_connector_instance_views.xml`, `__manifest__.py`, existing webhook tests, `ai.md`.

### 2026-11-12 — `20.0.1.18.0` Centralized WooCommerce Settings page

Added a WooCommerce section under the standard Odoo **Settings** app so managers can select a store and manage its four webhook resource switches without leaving Settings.

**Settings model:** `wizard/res_config_settings.py` inherits `res.config.settings` with `woo_instance_id` (Many2one, company ACL via existing instance access domain) and four transient booleans (not `ir.config_parameter`, not related write-through). Onchange / create loads the selected instance's stored switches. `set_values()` writes only to the selected instance so the existing save-diff orchestration in `kits.woo.instance.write()` runs on Save.

**UI:** `views/res_config_settings_views.xml` — Instance selector + Create More Instance (opens existing instance form) + empty-state message + Webhook Configuration block (two-column settings switches). Menu Configuration → WooCommerce Settings opens Settings focused on this app (`kits_woo_action_config_settings`).

**company_id fix:** `kits.woo.webhook.company_id` now uses `precompute=True` so related company is present on INSERT (fixes re-enable after delete when `required=True`).

**Tests:** `tests/test_woo_res_config_settings.py` — picker load/switch independence, save targeting, no API without instance / unchanged switches, create-instance action, company ACL, re-enable company_id.

**Suite:** `odoo20-connectors-woo-tests`, `--test-tags=/kits_odoo_woocommerce_connector`: **0 failed, 0 error(s) of 161 tests**.

**Files created:** `wizard/res_config_settings.py`, `views/res_config_settings_views.xml`, `tests/test_woo_res_config_settings.py`.

**Files modified:** `wizard/__init__.py`, `views/kits_woocommerce_menus.xml`, `models/kits_woo_webhook.py`, `__manifest__.py`, `tests/__init__.py`, `ai.md`.

### 2026-11-12 — `20.0.1.18.1` Resource switches only in Settings

Removed the **Resource Webhooks** four-switch group from the store form Webhooks tab. Enable/pause of product/customer/order/coupon webhooks is done in Settings → WooCommerce. Store Webhooks tab keeps Delivery (public base URL + computed endpoints), Order Webhook Options, Refresh, and the detailed webhook list/actions.

**Files modified:** `views/kits_connector_instance_views.xml`, `__manifest__.py`, `ai.md`.

### 2026-11-12 — `20.0.1.18.2` Slim store Webhooks tab UI

On the store Webhooks tab only: removed computed endpoint fields and Order Webhook Options. Kept Public Odoo Base URL, short help, Refresh, and per-webhook list/actions. Moved `kits_auto_confirm_order` to WooCommerce Settings → Orders & Automation (order statuses were already there). Fields/compute logic unchanged elsewhere.

**Files modified:** `views/kits_connector_instance_views.xml`, `__manifest__.py`, `ai.md`.

### 2026-11-12 — Fix broken button icons (dashes)

Replaced invalid Odoo 20 icon names that rendered as `-` / `--`: Settings `oi-arrow-right` → `east`; webhook list `fa-refresh` → `refresh` (instance tab + webhook form).

**Files modified:** `views/res_config_settings_views.xml`, `views/kits_connector_instance_views.xml`, `views/kits_woo_webhook_views.xml`, `ai.md`.

### 2026-11-12 — `20.0.1.18.3` Webhook delivery uses `web.base.url`

Webhook delivery base URL resolves via `_woo_get_public_base_url()`: optional per-store `woo_webhook_public_base_url` override, else system parameter `web.base.url`. Removed Delivery input from the store Webhooks tab. Existing stored overrides still win when set (tunnels).

**Files modified:** `models/kits_connector_instance_webhook.py`, `models/kits_woo_webhook.py`, `views/kits_connector_instance_views.xml`, `tests/test_woo_webhook_management.py`, `__manifest__.py`, `ai.md`.

### 2026-11-12 — `20.0.1.19.0` Per-store Public Webhook URL + rebuild

Completed Public Webhook URL design on top of 18.3:

- Stored field `public_webhook_url` (label Public Webhook URL); pre-migrate renames/copies from `woo_webhook_public_base_url`; related alias kept.
- Fallback uses Odoo `get_base_url()` (not raw ICP only).
- Central helper `_get_webhook_delivery_url(topic)` + existing resource routes.
- Validation (http/https origin only; no path/query/fragment) + warnings (localhost/private/HTTP).
- Computed `effective_webhook_base_url` / `public_webhook_url_warning`.
- Settings → WooCommerce exposes Public Webhook URL, effective URL, warning, and **Rebuild Webhook Delivery URLs** (PUT existing remotes; preserve id/secret; skip unchanged; no auto-migrate remote updates).
- Store Webhooks tab stays operational only: Refresh + per-webhook list/actions (no Delivery group / Rebuild duplicate).
- Registration uses `_get_webhook_delivery_url`; refresh still pulls remote status/URL and does not push local URL changes.
- **Enable / re-enable** compares each local `delivery_url` to `_get_webhook_delivery_url(topic)` and **PUTs** via `_woo_register_remote()` when they differ (does not refresh-first in a way that keeps Woo on the old public URL). Unknown resource keys raise instead of no-op.

**Files created:** `migrations/20.0.1.19.0/pre-migrate.py`, `tests/test_woo_public_webhook_url.py`.

**Live verification (DB `odoo-20`, Local Woo Store → `localhost/wordpress`):** rebuild same-URL skipped; rebuild after Public URL change updated 6 remotes via PUT (ids/secrets kept); GET probe 200; invalid HMAC 401; valid HMAC accepted; duplicate delivery_id ignored; re-enable after URL change PUT 3 customer remotes. Port `2099` process was stale (POST 500); live HTTP confirmed on temporary `:2102`.

**Suite:** `odoo20-connectors-woo-tests`, `--test-tags=/kits_odoo_woocommerce_connector`: **0 failed, 0 error(s) of 177 tests** (after enable-url-push + multi-store rebuild regression tests).

**Files modified:** `models/kits_connector_instance_webhook.py`, `models/kits_woo_webhook.py`, `wizard/res_config_settings.py`, `views/res_config_settings_views.xml`, `views/kits_connector_instance_views.xml`, `tests/__init__.py`, `tests/test_woo_webhook_management.py`, `tests/test_woo_public_webhook_url.py`, `__manifest__.py`, `ai.md`.

### 2026-11-13 — Webhooks UI polish + live multi-store customer verification

**UI (same version `20.0.1.19.0`):**
- Confirmed store Webhooks tab has no Delivery / Rebuild (Settings only).
- List Delete is trash-icon only (`icon="delete"`, no written label); embedded list `delete="0"` to avoid double delete controls.

**Live / ops notes (DB `odoo-20`):**
- Store 1 (`wordpress`) customer create/update/delete verified after multi-DB selection fixed (`dbfilter` / selected DB). Without DB selection Woo POSTs return HTML 404.
- Store 2 (`wordpress2`): customer webhooks registered correctly but deliveries failed until local allow plugin `hello.php` was **activated** (`wp_safe_remote_post` blocked localhost). After activation: create #4/#5 → bindings synced; update #5 → waiting done; delete #5 → `deleted_remotely` + archived; Store 1 bindings unaffected.
- Woo delivers webhooks **async** via Action Scheduler (`woocommerce_deliver_webhook_async`), usually seconds later.
- Customer binding `sync_state=deleted_remotely` means soft-archive (`active=False`), not hard unlink — use Archived filter to see them.

**ai.md refresh:** Section 4 Webhooks rewritten for Settings vs store-tab split, HMAC auth, enable URL-push, multi-DB and local WP caveats; file table versions; customer `kits_connected_instance_names` note.

**Files modified:** `views/kits_connector_instance_views.xml`, `ai.md`.

### 2026-11-13 — `20.0.1.20.0` Complete Woo → Odoo product import workflow

Implemented the product import waiting-list architecture (mirroring customers without changing customer code), deferred images, daily incremental import, weight/price conversion, extra field mapping, webhook eligibility/batching, and order-time unknown product fetch.

**New**
- `kits.woo.product.waiting` — draft/processing/done/failed/cancelled; image_state pending/done; dedupe; ≤50 batch; 3 retries; FOR UPDATE SKIP LOCKED
- `kits.woo.product.field.mapping` — validated Woo field/meta → safe Odoo template/variant fields
- Crons: product waiting (5m), product images (50m), daily auto import (1d)
- Settings: Use Sales Description, Odoo Weight Unit, scheduler enable/interval/user
- Store settings: regular/sale pricelists, Woo weight unit, default category, auto import + checkpoint, create default OFF, copy prices/images labels
- Tests: `tests/test_woo_product_waiting.py`

**Changed**
- `_woo_import_products` → catalog sync → enqueue waiting → process this fetch’s rows
- `_woo_import_one_product` → optional deferred images; virtual→service; weight convert; pricelist sync; extra mappings; unsupported types rejected
- Product webhooks → eligibility + waiting queue (no immediate import except delete)
- Order product match → fetch/import unknown products with immediate images
- Customer workflow intentionally untouched

**Migration:** `migrations/20.0.1.20.0/post-migrate.py`

**Suite:** DB `odoo-20`, `--test-tags=kits_woo`: **0 failed, 0 error(s) of 187 tests**.

**Files created:** `models/kits_woo_product_waiting.py`, `models/kits_woo_product_field_mapping.py`, `views/kits_woo_product_waiting_views.xml`, `data/ir_cron_product_waiting.xml`, `migrations/20.0.1.20.0/post-migrate.py`, `tests/test_woo_product_waiting.py`

**Files modified:** `models/__init__.py`, `models/kits_connector_instance.py`, `models/kits_connector_instance_product.py`, `models/kits_connector_instance_webhook.py`, `models/kits_connector_instance_order.py`, `models/kits_connector_sync_job.py`, `wizard/res_config_settings.py`, `views/*`, `security/ir.access.csv`, `tests/common.py`, `tests/test_woo_webhook_management.py`, `tests/test_woo_deletion_rules.py`, `tests/__init__.py`, `__manifest__.py`, `ai.md`

### 2026-11-14 — `20.0.1.21.0` Attribute terms menu + coupon webhook hardening

Audited **Product Attribute Terms** and **Product Coupons** against import/bind/multi-store/webhook/deletion expectations. Did **not** add customer/product-style waiting lists where the architecture already uses sync jobs (attributes) or immediate webhook jobs (coupons).

**Implemented**
- Menu **Product → Product Attribute Terms** (generic bindings for `product.attribute.value`, external id `attrId:termId`)
- Menu label **Product Coupons** for `kits.woo.coupon`
- Attribute/term import: per-term try/except + `_kits_log_operation`; attribute-level failure logging
- Variable product import: match/bind `product.attribute` by Woo attribute id when present
- Coupon import failures logged via `_kits_log_operation`; binding `external_data.date_modified` stored; coupon webhooks skip stale payloads
- Tests: multi-store attribute term isolation; coupon create/update webhook + stale skip

**Intentionally unchanged**
- No attribute webhooks / waiting list (Woo has no attribute topics; catalog stays sync-job)
- No coupon waiting list (immediate `woo_webhook_coupon` like orders)
- Customer / product waiting workflows untouched

**Suite:** DB `odoo-20`, `--test-tags=kits_woo`: **0 failed, 0 error(s) of 190 tests** (includes new attribute-term isolation, term resilience, and coupon create/update/stale webhook tests).

### 2026-11-14 — `20.0.1.22.0` Connector-owned catalog + seven Product menus + coupon waiting

Implemented the required catalog architecture: seven Product menus open connector-side records; categories/tags/attributes/terms are store-owned models; coupons use a waiting list like customers/products.

**New models**
- `kits.woo.category`, `kits.woo.tag`, `kits.woo.attribute`, `kits.woo.attribute.term` — `(instance_id, woo_id)` unique; sync state; optional native attribute/value links
- `kits.woo.coupon.waiting` — draft/processing/done/failed; dedupe; ≤50 batch; 3 retries; FOR UPDATE SKIP LOCKED
- Cron `ir_cron_woo_coupon_waiting` (5m); job `woo_process_coupon_waiting`

**Menus / views**
- Products → `kits.woo.product.binding` (enriched: SKU, prices, woo categories/tags M2M)
- Product Variants → `kits.woo.variant.binding` (combination, prices, stock rule, sync)
- Product Categories / Attributes / Attribute Terms / Tags / Coupons → new connector models
- Removed obsolete generic “Product Bindings” duplicate menu

**Workflows**
- Catalog import upserts connector records; product import attaches woo categories/tags on bindings
- Coupon import + create/update webhooks → waiting list; delete remains immediate soft-delete
- Order discount lines include coupon codes when Woo payload has them
- Coupon fields: `exclude_sale_items`, `usage_count` preserved/exposed

**Migration:** `migrations/20.0.1.22.0/post-migrate.py` backfills `kits.woo.category` / `tag` from legacy generic bindings (jsonb-safe name cast)

**Security:** ACL rows for new catalog + coupon waiting models (user/manager)

**Webhook auth (unchanged):** HMAC-SHA256 via `X-WC-Webhook-Signature` and per-webhook secret (`_woo_verify_webhook_signature`); no weakening

**Tests:** `tests/test_woo_catalog_menus.py`; coupon import assertions updated for waiting-list summaries

**Intentionally unchanged:** customer export unsupported; invoice export unsupported; order/stock waiting remain job-based as before; attribute sync stays sync-job (no Woo attribute webhooks)

**Files created:** `models/kits_woo_catalog.py`, `models/kits_woo_coupon_waiting.py`, `views/kits_woo_catalog_views.xml`, `data/ir_cron_coupon_waiting.xml`, `migrations/20.0.1.22.0/post-migrate.py`, `tests/test_woo_catalog_menus.py`

**Files modified:** product/variant bindings, catalog/product/coupon/order/webhook/sync_job, coupon model, menus, binding/coupon views, `security/ir.access.csv`, `tests/__init__.py`, `tests/test_woo_catalog_coupon_webhook.py`, `__manifest__.py`, `ai.md`


### 2026-11-14 — `20.0.1.23.0` Category/tag connector-side source of truth

**Architecture**
- `kits.woo.category` / `kits.woo.tag` are the only WooCommerce category/tag source for product sync.
- Import/export no longer create, update, or bind native `product.category` / `product.tag`.
- Product bindings use `woo_category_ids` / `woo_tag_ids` (same-store, exported-only); native M2Ms cleared on import.
- Product export payload categories/tags come solely from connector external IDs.
- Export status: Not yet exported / Exported / Update Required / Error; Export Selected list action; parent-first category export.
- Case-insensitive per-store name/slug uniqueness; circular and cross-store parents rejected.
- Coupons resolve category restrictions via `kits.woo.category` (text Woo IDs remain export fallback).

**Migration:** `migrations/20.0.1.23.0/post-migrate.py` — nullable external_id; drop tag name unique; migrate binding assignments via odoo_* links; log unmappable rows.

**Tests:** `tests/test_woo_category_tag_sot.py` plus updated catalog menu/hierarchy assertions.

**Files:** `models/kits_woo_catalog.py`, `models/kits_connector_instance_catalog.py`, `models/kits_woo_product_binding.py`, `models/kits_connector_instance_product.py`, `models/kits_connector_instance_coupon.py`, `views/kits_woo_catalog_views.xml`, `views/kits_woo_binding_views.xml`, migration, tests, `__manifest__.py`, `ai.md`.

### 2026-11-16 — `20.0.1.24.0` Connected Stores Many2many + customer filters

**Change**
- Replaced the Connectors-tab Char display (`kits_connected_instance_names`) with stored read-only Many2many `res.partner.woo_instance_ids` → `kits.woo.instance` (label **Connected Stores**).
- Values come only from active `kits.woo.customer.binding` records (one store per active binding; no duplicates; soft-delete clears the store).
- WooCommerce → Customers: dedicated search view with **Has WooCommerce Store**, **No WooCommerce Store**, and Group By **Connected Store**. Default filter keeps the previous “linked customers” UX; domain is top-level contacts so the No-Store filter works.
- Customer import/webhook/matching/export rules unchanged.

**Migration:** `migrations/20.0.1.24.0/post-migrate.py` rebuilds `res_partner_woo_instance_rel` from active bindings.

**Tests:** `tests/test_woo_customer_connected_stores.py`

**Files:** `models/res_partner.py`, `models/kits_woo_customer_binding.py`, `views/res_partner_views.xml`, `views/kits_woocommerce_menus.xml`, migration, tests, `__manifest__.py`, `ai.md`.

### 2026-11-16 — `20.0.1.25.0` Customer form sync helpers cleanup

**Change**
- Removed obsolete customer Fetch/Import server actions from the Contacts Action menu in favour of Sync Operations.
- Dropped leftover `kits.woo.customer.fetch` model metadata if present.

**Migration:** `migrations/20.0.1.25.0/post-migrate.py`

### 2026-11-16 — `20.0.1.26.0` Per-store product names, descriptions, variant titles

**Architecture**
- Native `product.template` / `product.product` stay master for shared data; store presentation lives on existing `kits.woo.product.binding` / `kits.woo.variant.binding`.
- `title`, `description`, `description_short` on product bindings and `title` on variant bindings are `translate=True`; store `lang_id` selects values on import/export.
- Product binding `external_id` optional until first successful export/import (pending store notes).
- Export payloads use `_woo_build_product_export_payload` (store title/descriptions, never blank name). Optional `update_groups` for partial updates (`basic_details`, `price`, `images`, `status`, …).
- WooCommerce REST variations have no independent `name` field — variant titles are store-note only and are not sent as `name` on variation API calls.
- Import updates the store note only for matched products; warns when overwriting unexported local titles (`sync_state=not_synced`).
- Prepare on store link / export initializes empty presentation fields without overwriting customs; maps native categories to connector cats (assign only if exported).
- UI: binding list/form show store vs native names; search; product form **Store Notes** smart button.

**Migration:** `migrations/20.0.1.26.0/post-migrate.py` — nullable product `external_id`; fill empty titles/descriptions/variant titles from native (no overwrite).

**Tests:** `tests/test_woo_store_presentation.py`

**Files:** `models/kits_woo_product_binding.py`, `models/kits_connector_instance.py`, `models/kits_connector_instance_product.py`, `models/product_template.py`, `views/kits_woo_binding_views.xml`, `views/product_template_views.xml`, migration, tests, `__manifest__.py`, `ai.md`.

### 2026-11-16 — `20.0.1.27.0` Slim product binding fields + form redesign

**Change**
- Removed unused `kits.woo.product.binding` fields: `product_type`, `taxable`, `virtual`, `sku`, `regular_price`, `sale_price`, `variant_count`, `store_create_date`, legacy `category_ids` / `tag_ids`.
- Product binding form redesigned around store title, native product, descriptions, connector catalog, variants, and sync metadata.
- Import/export/prepare no longer write the removed snapshot fields.

**Migration:** `migrations/20.0.1.27.0/post-migrate.py`

**Files:** `models/kits_woo_product_binding.py`, `models/kits_connector_instance.py`, `models/kits_connector_instance_product.py`, `views/kits_woo_binding_views.xml`, tests, `__manifest__.py`, `ai.md`.

### 2026-11-16 — `20.0.1.28.0` Automatic catalog prep on product import/export

**Change**
- Slug-aware `_find` / ensure helpers for categories and tags (same-store only).
- Export: `_woo_prepare_catalog_for_product_export` once per job (remote sync → export missing **assigned** cats/tags + parents → validate). Store row `FOR UPDATE` lock.
- Product notes may assign pending same-store cats/tags; invalid assignments never silently omitted from payloads.
- Tests: `tests/test_woo_catalog_auto_sync.py`.

**Files:** `models/kits_woo_catalog.py`, `models/kits_connector_instance_catalog.py`, `models/kits_connector_instance_product.py`, `models/kits_woo_product_binding.py`, tests, `__manifest__.py`, `ai.md`.

### 2026-11-16 — `20.0.1.29.0` Assigned-only catalog export hardening

**Root cause addressed**
- Remote category sync could raise unique `external_id` conflicts when a slug-matched pending row collided with another local row that already owned the Woo id (or when `external_id` was the string `"False"`). Incomplete product payloads could also clear category parents.

**Change**
- `_kits_norm_external_id` + create/write normalization; migration clears bad `external_id` values.
- Resolve helpers: match by id first; slug/name only when the local row is still pending (never steal another id).
- Import create: catch `ValidationError`, update the existing owner.
- Import: preserve `parent_id` when Woo payload omits `parent`.
- Export prep: re-collect assignments after sync; validate messages include SKU and missing parent/child names.
- Tests: collision, parent preserve, `"False"` normalization, SKU in validation error.

**Migration:** `migrations/20.0.1.29.0/post-migrate.py`

**Files:** `models/kits_woo_catalog.py`, `models/kits_connector_instance_catalog.py`, `models/kits_connector_instance_product.py`, `tests/test_woo_catalog_auto_sync.py`, migration, `__manifest__.py`, `ai.md`.

### 2026-12-21 — `20.0.1.30.0` Emipro-like category workflow

**What changed**
- `models/kits_connector_instance_product.py` — `_woo_prepare_product_binding_for_store(..., assign_pending_native_category=False)` + `_woo_category_chain_assignable` + `_woo_export_products`: during product export (when `update_groups` includes `basic_details`), empty `binding.woo_category_ids` auto-maps native `template.categ_id` chains into store-local `kits.woo.category` rows and attaches the leaf (including pending rows) so catalog prep reconciles or creates all ancestors parent-first and sends Woo category IDs on export. Unrelated pending catalog rows stay untouched; price/image/inventory/status-only exports still skip catalog prep.
- `models/kits_woo_catalog.py` — `_kits_assert_unique_name_slug`: keeps `slug` unique store-wide and scopes `kits.woo.category` name uniqueness to `(instance_id, parent_id)` so distinct branches may share leaf names (tags stay store-wide unique). `KitsWooCategory._find`: added optional `name` + `parent_id` lookup (preferring pending rows; avoids guessing across multiple branches when `parent_id` is unknown).
- `models/kits_connector_instance_catalog.py` — `_woo_sort_remote_categories` for topological parent-before-child import across arbitrary depth; `_woo_resolve_local_category` matches `external_id` → pending `slug` → pending `(name, parent_id)` without stealing another row's ID; `_woo_export_selected_categories` acquires store lock (`_woo_with_catalog_store_lock`); `_woo_export_one_woo_category` normalizes IDs via `_kits_norm_external_id`, persists `slug` on update/create, validates response dict + `id`, and reconciles WooCommerce `term_exists` conflicts via `_woo_reconcile_existing_remote_category` (`resource_id` → `slug` → `(name, parent)`, refusing to steal IDs owned by another local row).
- `tests/common.py` — default `create_category` stub only when a test has not configured `create_category`.
- `tests/test_woo_catalog_auto_sync.py` — 8 new tests covering 3-level native category auto-mapping + repeated export reuse, remote-existing-unmapped reconciliation without slug, multiple assigned categories (mapped + missing), shared leaf names under different parents, `term_exists` reconciliation + non-steal guard, multi-store isolation, and out-of-order 3-level topological import.

**Validation**
- `py_compile` on all modified Python files: **Passed**.
- DB `odoo-20`, `-u kits_odoo_woocommerce_connector --test-tags=kits_woo --stop-after-init`: **0 failed, 0 error(s) of 250 tests** (308 stats tests, 39.64s).
- Base connector (`kits_odoo_base_connector`) unchanged; base `ai.md` unchanged.

**Remaining limitations**
- Live Odoo process (`odoo20-woo` on port 2099) needs a restart/upgrade to load `20.0.1.30.0` Python changes.
- Updating a product's native `categ_id` after `binding.woo_category_ids` is already populated does not overwrite the explicit store-note categories (Store Note remains the per-store override).

**Files:** `models/kits_woo_catalog.py`, `models/kits_connector_instance_catalog.py`, `models/kits_connector_instance_product.py`, `tests/common.py`, `tests/test_woo_catalog_auto_sync.py`, `__manifest__.py`, `ai.md`.

### 2026-12-21 — `20.0.1.31.0` Stock synchronization hardening & WooCommerce → Odoo stock import

**What changed**
- `models/kits_connector_instance.py` — Added per-store stock settings: `woo_stock_location_id` (optional internal location overriding `warehouse_id.lot_stock_id`), `woo_stock_field` (`free_qty` default / `qty_available`), `woo_allow_negative_stock` (default `False`), `woo_auto_import_stock` (default `False`), `woo_validate_stock_adjustment` (default `True`), `woo_webhook_import_stock` (default `False`), and `woo_last_stock_import`. Added `_woo_get_stock_location()`, `action_woo_import_inventory()`, and scheduled `woo_import_inventory` enqueue in `_cron_woo_schedule_jobs()` (deduplicated, disabled by default).
- `models/kits_woo_product_binding.py` — Added explicit `skip_stock_sync` opt-out (default `False`) on `kits.woo.variant.binding` so legacy bindings with `manage_stock=False` continue exporting stock as before; updated `_woo_export_quantity(free_qty, *, allow_negative=False)` to clamp negative quantities to `0` by default.
- `models/kits_connector_instance_inventory.py` — Hardened `_woo_export_inventory`: location-scoped quantity reads (`location=location.id, warehouse_id=False`), location-scoped `stock_from` move filtering, configurable `woo_stock_field`, negative clamping, non-storable & `skip_stock_sync` skipping, simple + variation handling, partial API failure isolation. Implemented `_woo_import_inventory` and `_woo_apply_imported_stock_for_binding`: reconciles target location actual quantity (`qty_available`) to WooCommerce `stock_quantity` via Odoo 20 `stock.quant` (`inventory_mode=True` + `action_apply_inventory()` when `woo_validate_stock_adjustment=True`, or draft `inventory_quantity` when `False`), skips unchanged quantities via `uom_id.compare(...) == 0` (preventing duplicate adjustments on retries/repeats), skips `manage_stock=False` / `stock_quantity is None`, handles simple products and variable variations, and runs with `kits_woo_skip_stock_export=True` to prevent export loops.
- `models/stock_move.py` — Added `kits_woo_skip_stock_export` loop-prevention guard in `_action_done` and filtered `_woo_schedule_inventory_export_for_moves` by each store's `_woo_get_stock_location()` hierarchy (`parent_path`) so moves in Warehouse B never trigger exports for Store A.
- `models/kits_connector_instance_product.py` — `_woo_export_variations` sets `manage_stock` from `bool(template.is_storable)` rather than hardcoded `True`.
- `models/kits_connector_instance_webhook.py` — Added opt-in `_woo_apply_webhook_stock` gated by `woo_webhook_import_stock` (default `False`, keeping ordinary product webhooks stock-free by default) and disabled `woo_auto_import_stock` / `woo_webhook_import_stock` on store deactivation.
- `models/kits_connector_sync_job.py`, `wizard/kits_woo_sync_wizard.py`, `views/kits_connector_instance_views.xml`, `views/kits_woo_binding_views.xml` — Added `_run_woo_import_inventory`, wizard `import_stock` operation, Stock Synchronization store settings group, `woo_last_stock_import` status field, and `skip_stock_sync` on variant binding views.
- `tests/test_woo_stock_sync.py`, `tests/__init__.py`, `tests/test_woo_wizard_all_operations.py`, `tests/test_woo_catalog_coupon_webhook.py` — Added 15 comprehensive stock synchronization tests and updated wizard operation assertions for `import_stock`.

**Validation**
- `py_compile` on all modified Python files: **Passed**.
- DB `odoo-20`, `-u kits_odoo_woocommerce_connector --test-tags=kits_woo --stop-after-init`: **0 failed, 0 error(s) of 265 tests** (`325` stats tests, `44.82s`, `29949` queries).
- Base connector (`kits_odoo_base_connector`) and its `ai.md` remained untouched.

**Remaining limitations**
- Lot/serial-tracked products (`tracking != 'none'`) are not automatically assigned lot numbers on WooCommerce stock import because WooCommerce has no lot/serial field; untracked quants are reconciled.
- `odoo20-woo` has been upgraded to `20.0.1.31.0` and live stock export was verified against `http://localhost/wordpress`; restart any previously running debug server on port `2099` if it was started before the upgrade.

**Files:** `models/kits_connector_instance.py`, `models/kits_connector_instance_inventory.py`, `models/kits_connector_instance_product.py`, `models/kits_connector_instance_webhook.py`, `models/kits_connector_sync_job.py`, `models/kits_woo_product_binding.py`, `models/stock_move.py`, `wizard/kits_woo_sync_wizard.py`, `views/kits_connector_instance_views.xml`, `views/kits_woo_binding_views.xml`, `tests/__init__.py`, `tests/test_woo_stock_sync.py`, `tests/test_woo_wizard_all_operations.py`, `tests/test_woo_catalog_coupon_webhook.py`, `__manifest__.py`, `ai.md`.

### 2026-12-22 — `20.0.1.32.0` Emipro-aligned Product Attribute Flow (Select/Text Mode, Variation Flags, Import Reconciliation)

**Product Attribute functionality**
- **Instance-level Attribute Export Type (`woo_attribute_type`):** Added store-scoped selection on `kits.woo.instance` (under **WooCommerce Settings → Product & Catalog**):
  - **Select mode (`select`):** Creates or reuses global WooCommerce attributes (`POST /products/attributes`) and synchronizes/reconciles global terms (`POST /products/attributes/{id}/terms`) per store, persisting `kits.woo.attribute`, `kits.woo.attribute.term`, `kits.connector.binding` (`product.attribute`), and composite `kits.connector.binding` (`product.attribute.value` with `"{woo_attr_id}:{term_id}"`). Includes global attribute `id` in both parent product `payload['attributes']` and variation `payload['attributes']`. Reuses existing local or remote mappings (matching case-insensitive `name` / normalized `slug` and reconciling `term_exists` conflicts via `data.resource_id`) without creating duplicates.
  - **Text mode (`text`, default):** Exports attributes as product-specific custom attributes (no global attribute `id`, no global attribute/term API calls), preserving existing Kits behaviour for existing stores.
- **Variation flag (`create_variant`):** `_woo_attribute_creates_variants(attribute)` derives WooCommerce `variation` from `product.attribute.create_variant != 'no_variant'` (`always` / `dynamic` → `variation: True`; `no_variant` → `variation: False`). Both variable products (mixed variation + `no_variant` attributes) and simple products with `no_variant` attributes export visible attributes without creating unwanted variations.
- **Attribute & term import (preserved & hardened):** `_woo_import_one_attribute` and `_woo_import_one_attribute_term` keep paginated import, metadata updates (`slug`, `display_type`, `order_by`, `has_archives`), and per-term error isolation, and now add case-insensitive (`=ilike`) matching fallback and `odoo_attribute_id` / `odoo_attribute_value_id` lookup fallback to prevent duplicate attributes/values.
- **Variable product import & reconciliation:** `_woo_import_one_product` now reconciles existing variable templates (`_woo_template_needs_attribute_reconcile` + `_woo_import_variable_product(..., existing_template=True)`) when WooCommerce introduces new option values or a new variation attribute, merging values non-destructively via `Command.link` instead of overwriting with `Command.set`. Variant linking checks SKU and existing `kits.woo.variant.binding`, and restricts the single-variant fallback to `ptype != 'variable'` so invalid variation combinations fail safely instead of linking to the wrong variant.

**Technical implementation**
- `models/kits_connector_instance.py` — Added `woo_attribute_type` (`select` / `text`, default `text`).
- `views/kits_connector_instance_views.xml` — Exposed `woo_attribute_type` in the **Product & Catalog** settings group.
- `models/kits_woo_catalog.py` — Extended `KitsWooAttribute._find` (`slug`, `odoo_attribute_id`) and `KitsWooAttributeTerm._find` (`odoo_attribute_value_id`) while keeping all lookups store-isolated.
- `models/kits_connector_instance_catalog.py` — Hardened `_woo_import_one_attribute` / `_woo_import_one_attribute_term`; added `_woo_normalize_attribute_slug`, `_woo_extract_error_resource_id`, `_woo_upsert_global_attribute_mapping`, `_woo_ensure_global_attribute_for_export`, `_woo_upsert_global_attribute_term_mapping`, and `_woo_ensure_global_attribute_terms_for_export` (with per-term error isolation and `kits.connector.log` failure logging).
- `models/kits_connector_instance_product.py` — Updated `_woo_import_one_product`, `_woo_template_needs_attribute_reconcile`, `_woo_import_variable_product`, `_woo_assign_created_variant_skus`, `_woo_build_product_export_payload`, `_woo_attribute_creates_variants`, `_woo_export_attribute_payload`, and `_woo_export_variations`.
- `__manifest__.py` — Bumped version to `20.0.1.32.0`.

**Testing**
- Added `tests/test_woo_attribute_sync.py` (registered in `tests/__init__.py`) with 8 test methods covering Text mode, Select mode creation & reuse, remote attribute reuse & `term_exists` conflict reconciliation, `create_variant` variation flags on simple & variable products, multi-store isolation, variable product import reconciliation (new option, new attribute, case-insensitive matching, repeated imports), invalid combination rejection, metadata import, and partial term API failure isolation.
- Executed `py_compile` on all modified Python files: **Passed (exit code 0)**.
- Executed full regression suite without module upgrade (`odoo-20`, installed version `20.0.1.32.0`):
  `/home/keypress/workspace1/venv/bin/python3 /home/keypress/workspace1/odoo/odoo20/odoo-bin -c /home/keypress/workspace1/conf/odoo20.conf -d odoo-20 --http-port=2199 --test-tags=kits_woo --stop-after-init`
- Actual result: **Exit code `0` — 0 failed, 0 error(s) of 273 tests when loading database 'odoo-20'** (`335` stats tests, `48.42s`, `32150` queries). Targeted `TestWooAttributeSync` run (`--test-tags=/kits_odoo_woocommerce_connector:TestWooAttributeSync`): **Exit code `0` — 0 failed, 0 error(s) of 8 tests** (`10` stats tests, `2.72s`, `2171` queries). Read-only rollback payload probe verified all 7 Odoo → WooCommerce export scenarios (existing global attr reuse, existing term reuse + missing-only term create, parent & variation global IDs, multi-store isolation, `term_exists` conflict + 500 error isolation without mapping corruption, repeated export with 0 duplicate creates, and `no_variant` with `visible=True, variation=False` excluded from variations). All runs used mocked WooCommerce APIs; live WooCommerce API verification for `20.0.1.32.0` was not executed because `odoo20-woo` is still installed at `20.0.1.31.0`.
- **QA coverage gaps identified:**
  - No automated test for `create_variant='dynamic'` (both with 0 variants and with generated variants).
  - No automated test for `api.create_attribute` failure/conflict reconciliation fallback (slug-in-use retry) or non-recoverable `create_attribute` error logging.
  - No automated test for multi-page attribute/term pagination (`get_attributes` / `get_attribute_terms` across >1 page).
  - No automated test for variable product import when WooCommerce regenerates ALL variation IDs and SKUs after adding a 2+ value attribute while keeping the same parent Woo product ID.
  - No automated test for switching a store from Select mode back to Text mode when `kits.woo.attribute` mappings already exist.
- **QA issues discovered (not yet fixed):**
  1. **Duplicate template created when WooCommerce regenerates all variation IDs & SKUs on an existing variable product** (`models/kits_connector_instance_product.py`, `_woo_import_one_product`): `matched_template` is resolved only from `_woo_match_import_variant(row)` and does not fall back to `kits.woo.product.binding._find(self, external_id=woo_id)`. When WooCommerce keeps the same parent `woo_id` (e.g. `9900`) but replaces all variation IDs and SKUs (e.g. after adding a 2-value attribute), `_woo_import_one_product` returns `'created'` and creates a duplicate `product.template` instead of reconciling the existing template.
  2. **Contradictory `type='simple'` + `variation=True` payload for `create_variant='dynamic'` with 0 generated variants** (`models/kits_connector_instance_product.py`, `_woo_build_product_export_payload` / `_woo_export_attribute_payload`): when a template has a `dynamic` attribute and 0 generated variants, `_woo_template_is_variable` returns `False` (`type='simple'`) while `_woo_attribute_creates_variants` returns `True` (`variation=True`).

**Regression & compatibility**
- `woo_attribute_type` defaults to `'text'` so existing stores keep product-specific custom attribute export until opted into `'select'`.
- Existing product import/export, category sync, tag sync, stock sync, variation sync, and multi-store isolation were preserved and verified via the full `273`-test regression suite.
- `kits_odoo_base_connector` and `kits_odoo_base_connector/ai.md` were not modified.

**Known limitations**
- Global attributes and terms are exported/reconciled automatically during product export in Select mode; there is no separate standalone "Export Attributes" wizard operation.
- Non-variation WooCommerce attributes (`variation=False`) are exported from Odoo `no_variant` attributes, but are not auto-created as `no_variant` lines during WooCommerce → Odoo variable product import.
- Existing `odoo20-woo` dev DB needs `-u kits_odoo_woocommerce_connector` (and server restart if running) to load `20.0.1.32.0`.

**Files:** `models/kits_connector_instance.py`, `models/kits_woo_catalog.py`, `models/kits_connector_instance_catalog.py`, `models/kits_connector_instance_product.py`, `views/kits_connector_instance_views.xml`, `tests/__init__.py`, `tests/test_woo_attribute_sync.py`, `__manifest__.py`, `ai.md`.

### 2026-12-25 — Real-Time Bidirectional Stock Synchronization Hardening (`20.0.1.32.0`)

**Audit findings (existing vs gaps)**
- **Already implemented & preserved untouched:**
  - Odoo stock change detection (`models/stock_move.py`: `_action_done` → `_woo_schedule_inventory_export_for_moves`) scoped to each store's `_woo_get_stock_location()` (`woo_stock_location_id` or `warehouse_id.lot_stock_id`), guarded by `kits_woo_skip_stock_export`.
  - Targeted, deduplicated `woo_export_inventory` sync job creation/execution (`_woo_enqueue_inventory_export`, `_woo_export_inventory`), manual wizard (`export_stock`, `import_stock`), and scheduled cron (`_cron_woo_schedule_jobs`).
  - Odoo 20 `stock.quant` stock reconciliation (`_woo_apply_imported_stock_for_binding`, `_woo_import_inventory`) with `uom.compare(...) == 0` no-op skip, auto-apply vs draft mode, `manage_stock=False`/`None` skip, negative clamping, and `kits_woo_skip_stock_export=True`.
  - Webhook HTTP controller (`controllers/woo_webhook.py`), per-store `kits.woo.webhook` records, HMAC-SHA256 signature verification, `delivery_id` / `body_hash` deduplication, pending job superseding, and `kits.connector.sync.job` automatic retries/logging (`kits_odoo_base_connector` untouched).
- **Gaps fixed:**
  1. Variable product `product.updated` webhooks send `variations` as integer IDs (`[801, 802]`), not dicts; `_woo_apply_webhook_stock` previously skipped all non-dict items so variable product stock never updated via webhook.
  2. Standalone variation webhooks (`type == 'variation'`) were rejected by `_woo_product_webhook_is_eligible` even when a store `kits.woo.variant.binding` existed and `woo_webhook_import_stock=True`.
  3. `_woo_apply_webhook_stock` read raw webhook payload stock instead of fetching authoritative latest stock from WooCommerce API (vulnerable to delayed/out-of-order deliveries and lacking API failure retry propagation).
  4. `_woo_export_inventory` discarded WooCommerce PUT responses and stored no echo-suppression metadata, allowing echoed `product.updated` webhooks to corrupt Odoo on-hand quantities when `woo_stock_field='free_qty'` has reserved stock or when `fixed`/`percentage` rules apply.

**Newly implemented functionality & final bidirectional flow**
- **Odoo → WooCommerce:** Completed stock moves in a store's configured location enqueue/merge `woo_export_inventory`. `_woo_export_inventory` pushes stock via `update_product` / `update_variation`, captures the API response, and stores `last_exported_stock_qty`, `last_exported_stock_at`, and `last_exported_remote_modified` on `kits.woo.variant.binding.external_data`.
- **WooCommerce → Odoo (real-time webhook):** Signed `product.updated` / `product.created` webhooks arrive at `/kits_woo/webhook/<instance_id>/products`, pass HMAC/store/topic/dedupe checks, and enqueue `woo_webhook_product`. When `woo_webhook_import_stock=True`:
  - Resolves store-specific `kits.woo.variant.binding` rows first (skipping unmapped/deleted/`skip_stock_sync` products with zero API calls).
  - Fetches authoritative latest stock from WooCommerce (`api.get_product` for simple products, `api.get_variations` once for variable parents — reused by `_woo_prepare_product_payload_for_queue` via `prefetched_variations` — and `api.get_variation` for standalone `type == 'variation'` webhooks without queueing a standalone variation onto `kits.woo.product.waiting`).
  - Suppresses Odoo-originated export echoes via `_woo_is_odoo_stock_export_echo` (comparing `date_modified_gmt`/`date_modified <= last_exported_remote_modified`, with a 60s matching-quantity fallback window when timestamps are absent) while letting genuine WooCommerce changes reconcile normally.
  - Reuses `_woo_apply_imported_stock_for_binding` (updating the store's configured location with `kits_woo_skip_stock_export=True`, skipping unchanged quantities, clearing echo markers on genuine updates, and updating `woo_last_stock_import`).
  - Handles 404 responses safely and logs + re-raises transient API errors so `kits.connector.sync.job` retries with backoff.

**Changed files & methods**
- `services/woo_api.py` — Added `WooCommerceAPI.get_variation(product_id, variation_id)`.
- `models/kits_connector_instance_inventory.py` — Added `_WOO_STOCK_EXPORT_ECHO_WINDOW_SECONDS`; updated `_woo_export_inventory` to capture PUT responses and store export echo metadata; updated `_woo_apply_imported_stock_for_binding` to clear export echo markers on genuine import; added `_woo_is_odoo_stock_export_echo`.
- `models/kits_connector_instance_product.py` — Added optional `prefetched_variations=None` kwarg to `_woo_prepare_product_payload_for_queue` to avoid duplicate variation fetches on variable product webhooks.
- `models/kits_connector_instance_webhook.py` — Updated `_woo_process_product_webhook` (standalone variation stock handling + variation fetch reuse) and `_woo_apply_webhook_stock` (binding-first lookup, live API fetch for simple/variable/variation, echo suppression, savepoint isolation, 404 skip + transient failure retry propagation, `woo_last_stock_import` update).
- `tests/test_woo_stock_sync.py` — Updated `test_12` for live `api.get_product` fetch; added `test_16`–`test_20` and `TestWooStockWebhookHttp` covering simple/variable/variation webhooks, delayed payload fresh fetch, Odoo export echo loop prevention + genuine Woo change, missing bindings, multi-store/location isolation, API failure retries/404, invalid HTTP signatures, and duplicate deliveries.

**Tests executed & actual results**
- `py_compile` on all 5 modified Python files: **Passed (exit code 0)**.
- Focused stock suite on `odoo-20` (`--test-tags=/kits_odoo_woocommerce_connector:TestWooStockSync,/kits_odoo_woocommerce_connector:TestWooStockWebhookHttp`): **Exit code `0` — `0 failed, 0 error(s) of 21 tests`** (`25` stats tests, `8.45s`, `6782` queries).
- Full regression suite on `odoo-20` (`--test-tags=kits_woo`): **Exit code `0` — `0 failed, 0 error(s) of 279 tests`** (`343` stats tests, `50.46s`, `34185` queries).
- `kits_odoo_base_connector` and `__manifest__.py` were not modified.

**Remaining limitations**
- Real-time stock sync requires per-store opt-in flags to be enabled (`woo_auto_export_stock=True` for Odoo → Woo, and `woo_webhook_product_enabled=True` + `woo_webhook_import_stock=True` for Woo → Odoo) plus a publicly reachable Odoo webhook URL and active job-processing cron (`ir_cron_kits_connector_process_jobs`, default 5-minute interval; lower interval if sub-minute async job latency is desired).
- Lot/serial-tracked products (`tracking != 'none'`) remain unreconciled by lot because WooCommerce has no lot/serial field.
- Changes were verified via automated tests with mocked WooCommerce APIs on `odoo-20`; any running Odoo server (e.g., on `odoo20-woo`) must be restarted to load the updated Python code.

