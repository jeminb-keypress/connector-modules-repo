# -*- coding: utf-8 -*-
import logging

from odoo import fields, models
from odoo.exceptions import UserError

from odoo.addons.kits_odoo_base_connector.services.exceptions import ConnectorAPIError

_logger = logging.getLogger(__name__)

# Echo window (seconds) used when a remote update response or webhook lacks a
# comparable WooCommerce date_modified timestamp.
_WOO_STOCK_EXPORT_ECHO_WINDOW_SECONDS = 60


class KitsConnectorInstanceInventory(models.Model):
    _inherit = 'kits.woo.instance'

    # -------------------------------------------------------------------------
    # Odoo -> WooCommerce Stock Export
    # -------------------------------------------------------------------------

    def _woo_export_inventory(self, job=None):
        """Push Odoo stock quantities (store-location-scoped) to WooCommerce.

        Odoo remains the quantity source of truth for exports.

        Job payload keys (optional):
        - ``product_ids``: limit to these ``product.product`` IDs (event-driven / targeted)
        - ``sync_versions``: ``{product_id: version}`` to skip stale jobs
        - ``stock_from``: export only products with done moves in this store's location
          on or after this datetime
        - ``full``: when true, export all active product bindings (manual bulk / cron catch-up)
        """
        self.ensure_one()
        location = self._woo_get_stock_location()
        if not location:
            raise UserError(self.env._(
                'Configure a warehouse or stock location on "%(name)s" to export inventory.',
                name=self.name,
            ))

        api = self._woo_api()
        Binding = self.env['kits.woo.variant.binding']
        payload = (job.payload if job else None) or {}
        product_ids = self._woo_parse_id_list(payload.get('product_ids'))
        expected_versions = payload.get('sync_versions') or {}
        stock_from = payload.get('stock_from')
        if stock_from:
            moment = fields.Datetime.to_datetime(stock_from)
            moved_ids = self.env['stock.move'].search([
                ('state', '=', 'done'),
                ('date', '>=', moment),
                ('company_id', 'in', [False, self.company_id.id]),
                '|',
                ('location_id', 'child_of', location.id),
                ('location_dest_id', 'child_of', location.id),
            ]).mapped('product_id').ids
            if product_ids:
                product_ids = [pid for pid in product_ids if pid in set(moved_ids)]
            else:
                product_ids = moved_ids
            if not product_ids:
                return 'Inventory export finished: updated=0, skipped=0, failed=0'
        force_full = bool(payload.get('full')) or not product_ids

        domain = [
            ('instance_id', '=', self.id),
            ('active', '=', True),
            ('sync_state', 'not in', ('deleted', 'deleted_local')),
        ]
        if product_ids and not force_full:
            domain.append(('product_id', 'in', product_ids))
        elif force_full and not product_ids:
            # Cron recovery: prefer not_synced/error bindings; manual full still exports all.
            if payload.get('recovery_only'):
                domain.append(('sync_state', 'in', ('not_synced', 'error')))

        bindings = Binding.search(domain)
        updated = skipped = failed = 0
        errors = []
        products = bindings.mapped('product_id').exists()
        products = products.with_context(location=location.id, warehouse_id=False)
        binding_by_product = {b.product_id.id: b for b in bindings}
        stock_field = (
            self.woo_stock_field
            if self.woo_stock_field in ('free_qty', 'qty_available')
            else 'free_qty'
        )
        allow_negative = bool(self.woo_allow_negative_stock)

        for product in products:
            binding = binding_by_product.get(product.id)
            if not binding:
                skipped += 1
                continue
            if binding.skip_stock_sync or not product.is_storable:
                skipped += 1
                continue
            expected = expected_versions.get(str(product.id))
            if expected is not None and binding._kits_is_stale_job(expected):
                skipped += 1
                continue
            try:
                qty = float(getattr(product, stock_field, 0.0) or 0.0)
                stock_qty = binding._woo_export_quantity(
                    qty, allow_negative=allow_negative,
                )
                payload_body = {
                    'manage_stock': True,
                    'stock_quantity': stock_qty,
                    'stock_status': 'instock' if float(stock_qty or 0) > 0 else 'outofstock',
                }
                external_data = dict(binding.external_data or {})
                parent_id = external_data.get('parent_id') or (
                    binding.product_binding_id.external_id
                    if binding.product_binding_id.external_id != binding.external_id
                    else False
                )
                woo_id = int(binding.external_id)
                if parent_id:
                    remote_resp = api.update_variation(int(parent_id), woo_id, payload_body) or {}
                else:
                    remote_resp = api.update_product(woo_id, payload_body) or {}
                now = fields.Datetime.now()
                external_data['last_stock_qty'] = stock_qty
                external_data['last_exported_stock_qty'] = stock_qty
                external_data['last_exported_stock_at'] = fields.Datetime.to_string(now)
                remote_mod = ''
                if isinstance(remote_resp, dict):
                    remote_mod = self._woo_normalize_remote_datetime(
                        remote_resp.get('date_modified_gmt')
                        or remote_resp.get('date_modified')
                    )
                if remote_mod:
                    external_data['last_exported_remote_modified'] = remote_mod
                else:
                    external_data.pop('last_exported_remote_modified', None)
                binding.write({
                    'external_data': external_data,
                    'manage_stock': True,
                    'sync_date': now,
                    'sync_state': 'synced',
                    'sync_error': False,
                    'sync_version': binding.sync_version + 1,
                })
                updated += 1
            except Exception as exc:  # noqa: BLE001
                failed += 1
                message = str(exc)
                status = getattr(exc, 'status_code', None)
                if isinstance(exc, ConnectorAPIError) and status == 404:
                    message = self.env._(
                        'Remote WooCommerce product/variant %(id)s is missing. '
                        'Stock export did not recreate it.',
                        id=binding.external_id,
                    )
                    parent_id = (binding.external_data or {}).get('parent_id')
                    if parent_id:
                        binding._kits_mark_deleted_remote(message=message)
                    else:
                        self._woo_mark_product_deleted_remote(
                            binding.external_id, message=message,
                        )
                    errors.append(f'Product {product.id} / Woo {binding.external_id}: {message}')
                    self._kits_log_operation(
                        operation='woo_export_inventory',
                        status='failure',
                        level='error',
                        message=message,
                        details=f'product.product,{product.id}',
                        job=job,
                    )
                    continue
                errors.append(f'Product {product.id} / Woo {binding.external_id}: {message}')
                _logger.exception(
                    'WooCommerce inventory export failed for product %s', product.id,
                )
                binding._kits_mark_error(message)
                self._kits_log_operation(
                    operation='woo_export_inventory',
                    status='failure',
                    level='error',
                    message=message,
                    details=f'product.product,{product.id}',
                    job=job,
                )

        # Bindings pointing at deleted Odoo products
        for binding in bindings:
            if binding.product_id.id not in products.ids:
                skipped += 1
                binding._kits_mark_error(
                    self.env._('Bound Odoo product %(id)s is missing.', id=binding.product_id.id)
                )

        self.woo_last_stock_sync = fields.Datetime.now()
        summary = (
            f'Inventory export finished: updated={updated}, skipped={skipped}, failed={failed}'
        )
        if errors:
            summary = f'{summary}\n' + '\n'.join(errors[:20])
        return summary

    def _woo_enqueue_inventory_export(self, products, *, reason='stock_change'):
        """Enqueue a targeted inventory export for bound products (deduplicated)."""
        self.ensure_one()
        if not self._is_woocommerce() or not self.active or not self.woo_auto_export_stock:
            return self.env['kits.connector.sync.job']
        if not self._woo_get_stock_location():
            return self.env['kits.connector.sync.job']

        products = products.exists().filtered(lambda p: p.is_storable)
        if not products:
            return self.env['kits.connector.sync.job']

        bindings = self.env['kits.woo.variant.binding'].search([
            ('instance_id', '=', self.id),
            ('product_id', 'in', products.ids),
            ('active', '=', True),
            ('skip_stock_sync', '=', False),
            ('sync_state', 'not in', ('deleted', 'deleted_local')),
        ])
        if not bindings:
            return self.env['kits.connector.sync.job']

        # Mark not synced and bump versions so older jobs become stale.
        bindings._kits_mark_not_synced()
        sync_versions = {str(b.odoo_record_id): b.sync_version for b in bindings}
        product_ids = sorted({b.odoo_record_id for b in bindings})

        Job = self.env['kits.connector.sync.job']
        pending = Job.search([
            ('instance_id', '=', self._kits_instance_ref()),
            ('job_type', '=', 'woo_export_inventory'),
            ('state', 'in', ('pending', 'draft')),
        ])
        for job in pending:
            payload = dict(job.payload or {})
            if payload.get('full') or payload.get('recovery_only'):
                continue
            existing_ids = set(self._woo_parse_id_list(payload.get('product_ids')))
            merged = sorted(existing_ids | set(product_ids))
            versions = dict(payload.get('sync_versions') or {})
            versions.update(sync_versions)
            job.write({
                'payload': {
                    'product_ids': merged,
                    'sync_versions': versions,
                    'reason': reason,
                },
                'name': self.env._(
                    'WooCommerce: Inventory Export (%(store)s) — %(count)s products',
                    store=self.name,
                    count=len(merged),
                ),
            })
            if job.state == 'draft':
                job.action_enqueue()
            return job

        return self.action_create_sync_job(
            'woo_export_inventory',
            name=self.env._(
                'WooCommerce: Inventory Export (%(store)s) — %(count)s products',
                store=self.name,
                count=len(product_ids),
            ),
            payload={
                'product_ids': product_ids,
                'sync_versions': sync_versions,
                'reason': reason,
            },
            priority=5,
        )

    # -------------------------------------------------------------------------
    # WooCommerce -> Odoo Stock Import (Reconciliation)
    # -------------------------------------------------------------------------

    def _woo_apply_imported_stock_for_binding(
        self, binding, remote_payload, *, location=None, job=None,
    ):
        """Reconcile a bound Odoo variant's stock in the store location to WooCommerce.

        Sets the target location's actual quantity to the WooCommerce ``stock_quantity``
        using Odoo 20's ``stock.quant`` inventory adjustment API (NOT additive).

        Safeguards:
        - Skips non-storable, inactive, deleted, or ``skip_stock_sync`` bindings.
        - Skips WooCommerce records with ``manage_stock=False`` or missing ``stock_quantity``.
        - Skips without creating any adjustment when target quantity already equals
          the location's actual quantity (prevents duplicate adjustments on retries,
          repeated imports, and duplicate webhooks).
        - Runs with ``kits_woo_skip_stock_export=True`` so applying an imported
          inventory adjustment never triggers a stock export loop back to WooCommerce.
        - Respects ``woo_validate_stock_adjustment``: when ``True`` (default), applies
          immediately; when ``False``, leaves a draft ``inventory_quantity`` on the
          ``stock.quant`` for manual review.
        """
        self.ensure_one()
        if not binding or not binding.exists() or not binding.active:
            return 'skipped'
        if binding.instance_id != self:
            return 'skipped'
        if binding.sync_state in ('deleted', 'deleted_local') or binding.skip_stock_sync:
            return 'skipped'

        product = binding.product_id.exists()
        if not product or not product.is_storable:
            return 'skipped'

        if not isinstance(remote_payload, dict):
            return 'skipped'
        if remote_payload.get('manage_stock') is False:
            return 'skipped'

        raw_qty = remote_payload.get('stock_quantity')
        if raw_qty is None or raw_qty is False or raw_qty == '':
            return 'skipped'
        try:
            target_qty = float(raw_qty)
        except (TypeError, ValueError):
            return 'skipped'
        if target_qty < 0.0 and not self.woo_allow_negative_stock:
            target_qty = 0.0

        location = location or self._woo_get_stock_location()
        if not location:
            raise UserError(self.env._(
                'Configure a warehouse or stock location on "%(name)s" to import stock.',
                name=self.name,
            ))

        uom = product.uom_id
        current_qty = float(
            product.with_context(location=location.id, warehouse_id=False).qty_available or 0.0
        )
        if uom.compare(target_qty, current_qty) == 0:
            return 'skipped'

        Quant = self.env['stock.quant'].sudo()
        quant = Quant.search([
            ('product_id', '=', product.id),
            ('location_id', '=', location.id),
            ('lot_id', '=', False),
            ('package_id', '=', False),
            ('owner_id', '=', False),
            ('company_id', 'in', [False, self.company_id.id]),
        ], limit=1)

        other_subloc_qty = current_qty - (float(quant.quantity or 0.0) if quant else 0.0)
        desired_quant_qty = target_qty - other_subloc_qty

        # In draft/manual review mode, avoid duplicate writes when the pending count matches.
        if (
            not self.woo_validate_stock_adjustment
            and quant
            and quant.inventory_quantity_set
            and uom.compare(quant.inventory_quantity, desired_quant_qty) == 0
        ):
            return 'skipped'

        inventory_name = self.env._(
            'WooCommerce Stock Import (%(store)s)', store=self.name,
        )
        quant_ctx = {
            'inventory_mode': True,
            'inventory_name': inventory_name,
            'kits_woo_skip_stock_export': True,
        }
        QuantCtx = (
            self.env['stock.quant']
            .sudo()
            .with_company(self.company_id)
            .with_context(**quant_ctx)
        )
        if quant:
            quant = quant.sudo().with_company(self.company_id).with_context(**quant_ctx)
            quant.write({
                'inventory_quantity': desired_quant_qty,
                'inventory_quantity_set': True,
            })
        else:
            quant = QuantCtx.create({
                'product_id': product.id,
                'location_id': location.id,
                'inventory_quantity': desired_quant_qty,
            })

        if self.woo_validate_stock_adjustment:
            quant.with_context(**quant_ctx).action_apply_inventory()

        external_data = dict(binding.external_data or {})
        external_data['last_imported_stock_qty'] = target_qty
        external_data.pop('last_exported_stock_qty', None)
        external_data.pop('last_exported_stock_at', None)
        external_data.pop('last_exported_remote_modified', None)
        binding.with_context(kits_woo_skip_dirty=True).write({
            'external_data': external_data,
            'manage_stock': True,
            'sync_date': fields.Datetime.now(),
        })
        return 'updated'

    def _woo_is_odoo_stock_export_echo(self, binding, remote_payload):
        """Return True if a WooCommerce stock webhook payload echoes Odoo's own export.

        Prevents Odoo → WooCommerce stock exports from bouncing back via
        ``product.updated`` webhooks and corrupting Odoo stock (for example when
        ``woo_stock_field='free_qty'`` has reserved quantities, when fixed or
        percentage rules apply, or when a newer Odoo stock move occurred before
        the echo webhook arrived). Genuine WooCommerce-originated stock changes
        (newer ``date_modified`` or a different quantity) return False so they
        reconcile normally.
        """
        self.ensure_one()
        if not binding or not isinstance(remote_payload, dict):
            return False
        ext = binding.external_data or {}
        if (
            'last_exported_stock_qty' not in ext
            and not ext.get('last_exported_remote_modified')
        ):
            return False

        raw_qty = remote_payload.get('stock_quantity')
        incoming_qty = None
        if raw_qty not in (None, False, ''):
            try:
                incoming_qty = float(raw_qty)
                if incoming_qty < 0.0 and not self.woo_allow_negative_stock:
                    incoming_qty = 0.0
            except (TypeError, ValueError):
                incoming_qty = None

        product = binding.product_id.exists()
        uom = product.uom_id if product else None
        last_qty = ext.get('last_exported_stock_qty')
        qty_matches = False
        if incoming_qty is not None and last_qty is not None:
            try:
                last_qty_f = float(last_qty)
                qty_matches = (
                    uom.compare(incoming_qty, last_qty_f) == 0
                    if uom
                    else abs(incoming_qty - last_qty_f) < 1e-9
                )
            except (TypeError, ValueError):
                qty_matches = False

        exported_mod = ext.get('last_exported_remote_modified') or ''
        incoming_mod = self._woo_normalize_remote_datetime(
            remote_payload.get('date_modified_gmt')
            or remote_payload.get('date_modified')
        )
        if exported_mod and incoming_mod:
            if incoming_mod <= exported_mod:
                return True
            return False

        exported_at_str = ext.get('last_exported_stock_at')
        if exported_at_str and qty_matches:
            try:
                exported_at = fields.Datetime.to_datetime(exported_at_str)
            except Exception:  # noqa: BLE001
                exported_at = None
            if exported_at:
                age = (fields.Datetime.now() - exported_at).total_seconds()
                if 0 <= age <= _WOO_STOCK_EXPORT_ECHO_WINDOW_SECONDS:
                    return True
        return False

    def _woo_import_inventory(self, job=None):
        """Pull WooCommerce stock quantities and reconcile this store's Odoo stock location.

        Handles both simple products and variable product variations. Never creates
        products or modifies non-stock fields. Safe against partial API failures.

        Job payload keys (optional):
        - ``woo_ids``: list of WooCommerce product IDs to import stock for
        - ``product_ids``: list of Odoo ``product.product`` IDs to limit import to
        """
        self.ensure_one()
        location = self._woo_get_stock_location()
        if not location:
            raise UserError(self.env._(
                'Configure a warehouse or stock location on "%(name)s" to import stock.',
                name=self.name,
            ))

        api = self._woo_api()
        Binding = self.env['kits.woo.variant.binding']
        payload = (job.payload if job else None) or {}
        woo_ids = self._woo_parse_id_list(payload.get('woo_ids'))
        product_ids = self._woo_parse_id_list(payload.get('product_ids'))

        domain = [
            ('instance_id', '=', self.id),
            ('active', '=', True),
            ('skip_stock_sync', '=', False),
            ('sync_state', 'not in', ('deleted', 'deleted_local')),
        ]
        if product_ids:
            domain.append(('product_id', 'in', product_ids))
        bindings = Binding.search(domain)
        if not bindings:
            self.woo_last_stock_import = fields.Datetime.now()
            return 'Inventory import finished: updated=0, skipped=0, failed=0'

        binding_by_ext = {str(b.external_id): b for b in bindings}
        var_parent_ids = set()
        simple_ext_ids = set()
        for binding in bindings:
            parent_id = (binding.external_data or {}).get('parent_id') or (
                binding.product_binding_id.external_id
                if binding.product_binding_id.external_id != binding.external_id
                else False
            )
            if parent_id:
                var_parent_ids.add(str(parent_id))
            else:
                simple_ext_ids.add(str(binding.external_id))

        updated = skipped = failed = 0
        errors = []

        def _reconcile_one(binding, remote_data):
            nonlocal updated, skipped, failed
            try:
                with self.env.cr.savepoint():
                    outcome = self._woo_apply_imported_stock_for_binding(
                        binding, remote_data, location=location, job=job,
                    )
                if outcome == 'updated':
                    updated += 1
                else:
                    skipped += 1
            except Exception as exc:  # noqa: BLE001
                failed += 1
                message = str(exc)
                errors.append(
                    f'Product {binding.product_id.id} / Woo {binding.external_id}: {message}'
                )
                _logger.exception(
                    'WooCommerce stock import failed for product %s / Woo %s',
                    binding.product_id.id, binding.external_id,
                )
                self._kits_log_operation(
                    operation='woo_import_inventory',
                    status='failure',
                    level='error',
                    message=message,
                    details=f'product.product,{binding.product_id.id}',
                    job=job,
                )

        def _process_remote_product(woo_prod):
            nonlocal failed
            if not isinstance(woo_prod, dict) or not woo_prod.get('id'):
                return
            ext_id = str(woo_prod['id'])
            if woo_prod.get('type') == 'variable':
                if ext_id not in var_parent_ids:
                    return
                try:
                    variations = list(api.get_variations(int(ext_id)))
                except Exception as exc:  # noqa: BLE001
                    failed += 1
                    message = str(exc)
                    errors.append(f'Variable Woo {ext_id}: {message}')
                    _logger.exception(
                        'WooCommerce stock import failed fetching variations for Woo %s',
                        ext_id,
                    )
                    self._kits_log_operation(
                        operation='woo_import_inventory',
                        status='failure',
                        level='error',
                        message=message,
                        details=f'woo_product_id={ext_id}',
                        job=job,
                    )
                    return
                for variation in variations:
                    if not isinstance(variation, dict) or not variation.get('id'):
                        continue
                    vbind = binding_by_ext.get(str(variation['id']))
                    if vbind:
                        _reconcile_one(vbind, variation)
                return

            binding = binding_by_ext.get(ext_id)
            if binding:
                _reconcile_one(binding, woo_prod)

        if woo_ids or product_ids:
            target_ids = (
                [int(wid) for wid in woo_ids]
                if woo_ids
                else sorted({int(x) for x in (simple_ext_ids | var_parent_ids) if str(x).isdigit()})
            )
            for wid in target_ids:
                try:
                    woo_prod = api.get_product(int(wid))
                except Exception as exc:  # noqa: BLE001
                    failed += 1
                    message = str(exc)
                    errors.append(f'Woo {wid}: {message}')
                    _logger.exception(
                        'WooCommerce stock import failed fetching product %s', wid,
                    )
                    self._kits_log_operation(
                        operation='woo_import_inventory',
                        status='failure',
                        level='error',
                        message=message,
                        details=f'woo_product_id={wid}',
                        job=job,
                    )
                    continue
                _process_remote_product(woo_prod)
        else:
            for woo_prod in api.get_products():
                _process_remote_product(woo_prod)

        self.woo_last_stock_import = fields.Datetime.now()
        summary = (
            f'Inventory import finished: updated={updated}, skipped={skipped}, failed={failed}'
        )
        if errors:
            summary = f'{summary}\n' + '\n'.join(errors[:20])
        return summary
