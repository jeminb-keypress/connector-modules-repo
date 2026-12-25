# -*- coding: utf-8 -*-
"""Comprehensive tests for Emipro-aligned Product Attribute sync (Select/Text, variations, reconciliation)."""
from unittest.mock import MagicMock, patch

from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.kits_odoo_base_connector.services.exceptions import ConnectorAPIError

from .common import WooConnectorCommon


@tagged('post_install', '-at_install', 'kits_woo')
class TestWooAttributeSync(WooConnectorCommon):

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _create_attr(self, name, values, *, create_variant='always'):
        attr = self.env['product.attribute'].create({
            'name': name,
            'create_variant': create_variant,
        })
        vals = self.env['product.attribute.value'].create([
            {'name': label, 'attribute_id': attr.id} for label in values
        ])
        return attr, vals

    def _create_template(self, name, attr_lines, *, sku=False, instance=None):
        inst = instance or self.instance
        vals = {
            'name': name,
            'default_code': sku or False,
            'type': 'consu',
            'is_storable': True,
            'list_price': 25.0,
            'sale_ok': True,
            'company_id': self.company.id,
            'woo_instance_ids': [(6, 0, [inst.id])],
            'attribute_line_ids': [
                (0, 0, {
                    'attribute_id': attr.id,
                    'value_ids': [(6, 0, val_rs.ids)],
                })
                for attr, val_rs in attr_lines
            ],
        }
        return self.env['product.template'].create(vals)

    def _create_second_store(self, name='Second Woo Store'):
        return self.env['kits.woo.instance'].create({
            'name': name,
            'platform_type': 'woocommerce',
            'company_id': self.company.id,
            'warehouse_id': self.instance._woo_get_warehouse().id,
            'base_url': 'https://store2.attr.test',
            'woo_consumer_key': 'ck_attr2',
            'woo_consumer_secret': 'cs_attr2',
            'state': 'connected',
        })

    # ------------------------------------------------------------------
    # 1. Store default & Text mode (product-specific custom attributes)
    # ------------------------------------------------------------------

    def test_01_text_mode_exports_custom_attributes_without_global_calls(self):
        self.assertEqual(self.instance.woo_attribute_type, 'text')
        attr_size, vals_size = self._create_attr('TextSize', ['S', 'M'], create_variant='always')
        tmpl = self._create_template('Text Tee', [(attr_size, vals_size)])
        for idx, variant in enumerate(tmpl.product_variant_ids.sorted('id'), start=1):
            variant.default_code = f'TT-{idx}'

        api = MagicMock()
        api.create_product.return_value = {'id': 1100, 'images': []}
        api.create_variation.side_effect = [{'id': 1101}, {'id': 1102}]

        with self._patch_api(api):
            summary = self.instance._woo_export_products()

        self.assertIn('created=1', summary)
        api.get_attributes.assert_not_called()
        api.create_attribute.assert_not_called()
        api.create_attribute_term.assert_not_called()

        parent_payload = api.create_product.call_args.args[0]
        self.assertEqual(parent_payload['type'], 'variable')
        self.assertEqual(len(parent_payload['attributes']), 1)
        attr_entry = parent_payload['attributes'][0]
        self.assertNotIn('id', attr_entry)
        self.assertEqual(attr_entry['name'], 'TextSize')
        self.assertTrue(attr_entry['visible'])
        self.assertTrue(attr_entry['variation'])
        self.assertEqual(set(attr_entry['options']), {'S', 'M'})

        for call in api.create_variation.call_args_list:
            var_payload = call.args[1]
            self.assertNotIn('id', var_payload['attributes'][0])

    # ------------------------------------------------------------------
    # 2. Select mode: global attribute creation, term mapping & reuse
    # ------------------------------------------------------------------

    def test_02_select_mode_creates_global_attribute_terms_and_reuses_on_reexport(self):
        self.instance.woo_attribute_type = 'select'
        attr_color, vals_color = self._create_attr('SelectColor', ['Red', 'Blue'])
        tmpl = self._create_template('Select Shirt', [(attr_color, vals_color)])
        for idx, variant in enumerate(tmpl.product_variant_ids.sorted('id'), start=1):
            variant.default_code = f'SS-{idx}'

        api = MagicMock()
        api.get_attributes.return_value = iter([])
        api.create_attribute.return_value = {
            'id': 41, 'name': 'SelectColor', 'slug': 'pa_selectcolor',
            'type': 'select', 'order_by': 'menu_order', 'has_archives': False,
        }
        api.get_attribute_terms.return_value = iter([])
        api.create_attribute_term.side_effect = [
            {'id': 401, 'name': 'Red', 'slug': 'red'},
            {'id': 402, 'name': 'Blue', 'slug': 'blue'},
        ]
        api.create_product.return_value = {'id': 1200, 'images': []}
        api.create_variation.side_effect = [{'id': 1201}, {'id': 1202}]

        with self._patch_api(api):
            summary = self.instance._woo_export_products()

        self.assertIn('created=1', summary)
        api.create_attribute.assert_called_once()
        self.assertEqual(api.create_attribute_term.call_count, 2)

        # Parent product payload includes global attribute ID
        parent_payload = api.create_product.call_args.args[0]
        self.assertEqual(parent_payload['attributes'][0]['id'], 41)
        self.assertTrue(parent_payload['attributes'][0]['variation'])

        # Variation payloads include global attribute ID
        for call in api.create_variation.call_args_list:
            var_payload = call.args[1]
            self.assertEqual(var_payload['attributes'][0]['id'], 41)

        # Store-specific kits.woo.attribute + kits.woo.attribute.term + bindings persisted
        woo_attr = self.env['kits.woo.attribute']._find(self.instance, external_id='41')
        self.assertEqual(woo_attr.odoo_attribute_id, attr_color)
        self.assertEqual(len(woo_attr.term_ids), 2)
        self.assertEqual(
            self.instance._woo_find_odoo('product.attribute', '41'),
            attr_color,
        )
        self.assertEqual(
            self.instance._woo_find_odoo('product.attribute.value', '41:401'),
            vals_color.filtered(lambda v: v.name == 'Red'),
        )

        # Re-export: MUST reuse local mappings with ZERO duplicate global creates!
        api.create_attribute.reset_mock()
        api.create_attribute_term.reset_mock()
        api.update_product.return_value = {'id': 1200, 'images': []}
        api.update_variation.return_value = {}
        with self._patch_api(api):
            summary2 = self.instance._woo_export_products()

        self.assertIn('updated=1', summary2)
        api.create_attribute.assert_not_called()
        api.create_attribute_term.assert_not_called()
        self.assertEqual(api.update_product.call_args.args[1]['attributes'][0]['id'], 41)

    # ------------------------------------------------------------------
    # 3. Select mode: reconcile existing remote attributes & term_exists
    # ------------------------------------------------------------------

    def test_03_select_mode_reuses_remote_attribute_and_reconciles_term_exists(self):
        self.instance.woo_attribute_type = 'select'
        attr_mat, vals_mat = self._create_attr('Fabric', ['Cotton', 'Linen'])
        tmpl = self._create_template('Fabric Jacket', [(attr_mat, vals_mat)])
        for idx, variant in enumerate(tmpl.product_variant_ids.sorted('id'), start=1):
            variant.default_code = f'FJ-{idx}'

        api = MagicMock()
        # Remote already has global attribute "fabric" -> should reuse ID 55, not create!
        api.get_attributes.return_value = iter([
            {'id': 55, 'name': 'fabric', 'slug': 'pa_fabric', 'type': 'select'},
        ])
        api.get_attribute_terms.return_value = iter([
            {'id': 501, 'name': 'cotton', 'slug': 'cotton'},
        ])
        # Second term hits WooCommerce term_exists conflict with data.resource_id=502
        api.create_attribute_term.side_effect = ConnectorAPIError(
            'term_exists',
            status_code=400,
            details='{"code":"term_exists","data":{"resource_id":502}}',
        )
        api.create_product.return_value = {'id': 1300, 'images': []}
        api.create_variation.side_effect = [{'id': 1301}, {'id': 1302}]

        with self._patch_api(api):
            summary = self.instance._woo_export_products()

        self.assertIn('created=1', summary)
        api.create_attribute.assert_not_called()
        self.assertEqual(api.create_product.call_args.args[0]['attributes'][0]['id'], 55)

        woo_attr = self.env['kits.woo.attribute']._find(self.instance, external_id='55')
        self.assertEqual(woo_attr.odoo_attribute_id, attr_mat)
        self.assertEqual(set(woo_attr.term_ids.mapped('external_id')), {'501', '502'})

    # ------------------------------------------------------------------
    # 4. Variation flag based on Odoo create_variant configuration
    # ------------------------------------------------------------------

    def test_04_variation_flag_respects_create_variant_on_simple_and_variable(self):
        self.instance.woo_attribute_type = 'select'
        attr_size, vals_size = self._create_attr('VarSize', ['S', 'L'], create_variant='always')
        attr_spec, vals_spec = self._create_attr('BrandSpec', ['Kits'], create_variant='no_variant')

        # Variable product with BOTH an 'always' variation attr and a 'no_variant' info attr
        tmpl_var = self._create_template(
            'Mixed Attr Shirt',
            [(attr_size, vals_size), (attr_spec, vals_spec)],
        )
        for idx, variant in enumerate(tmpl_var.product_variant_ids.sorted('id'), start=1):
            variant.default_code = f'MX-{idx}'

        api = MagicMock()
        api.get_attributes.return_value = iter([])
        api.create_attribute.side_effect = [
            {'id': 61, 'name': 'VarSize', 'slug': 'pa_varsize', 'type': 'select'},
            {'id': 62, 'name': 'BrandSpec', 'slug': 'pa_brandspec', 'type': 'select'},
        ]
        api.get_attribute_terms.return_value = iter([])
        api.create_attribute_term.side_effect = [
            {'id': 611, 'name': 'S'}, {'id': 612, 'name': 'L'},
            {'id': 621, 'name': 'Kits'},
        ]
        api.create_product.return_value = {'id': 1400, 'images': []}
        api.create_variation.side_effect = [{'id': 1401}, {'id': 1402}]

        with self._patch_api(api):
            self.instance._woo_export_products()

        parent_attrs = {
            a['name']: a for a in api.create_product.call_args.args[0]['attributes']
        }
        self.assertTrue(parent_attrs['VarSize']['variation'])
        self.assertEqual(parent_attrs['VarSize']['id'], 61)
        self.assertFalse(parent_attrs['BrandSpec']['variation'])
        self.assertTrue(parent_attrs['BrandSpec']['visible'])
        self.assertEqual(parent_attrs['BrandSpec']['id'], 62)

        # Variations only carry VarSize (not BrandSpec)
        self.assertEqual(api.create_variation.call_count, 2)
        for call in api.create_variation.call_args_list:
            v_attrs = call.args[1]['attributes']
            self.assertEqual(len(v_attrs), 1)
            self.assertEqual(v_attrs[0]['name'], 'VarSize')
            self.assertEqual(v_attrs[0]['id'], 61)

        # Simple product with ONLY a no_variant attribute exports type='simple' + visible attr
        tmpl_simple = self._create_template(
            'Simple With Spec', [(attr_spec, vals_spec)], sku='SWS-1',
        )
        api.create_product.reset_mock()
        api.create_variation.reset_mock()
        api.create_product.return_value = {'id': 1450, 'images': []}
        with self._patch_api(api):
            self.instance._woo_export_products(job=self.instance.action_create_sync_job(
                'woo_export_products', name='Export simple spec',
                payload={'template_ids': [tmpl_simple.id]},
            ))
        simple_payload = api.create_product.call_args.args[0]
        self.assertEqual(simple_payload['type'], 'simple')
        self.assertEqual(len(simple_payload['attributes']), 1)
        self.assertFalse(simple_payload['attributes'][0]['variation'])
        self.assertEqual(simple_payload['attributes'][0]['id'], 62)
        api.create_variation.assert_not_called()

    # ------------------------------------------------------------------
    # 5. Multi-store isolation (independent global IDs & modes)
    # ------------------------------------------------------------------

    def test_05_multi_store_isolation_for_select_and_text_modes(self):
        store2 = self._create_second_store('Store B')
        self.instance.woo_attribute_type = 'select'
        store2.woo_attribute_type = 'select'

        attr, vals = self._create_attr('MultiStoreSize', ['One', 'Two'])
        tmpl = self._create_template('Shared Multi Shirt', [(attr, vals)])
        tmpl.woo_instance_ids = [(6, 0, [self.instance.id, store2.id])]
        for idx, variant in enumerate(tmpl.product_variant_ids.sorted('id'), start=1):
            variant.default_code = f'MS-{idx}'

        api_a = MagicMock()
        api_a.get_attributes.return_value = iter([])
        api_a.create_attribute.return_value = {'id': 71, 'name': 'MultiStoreSize'}
        api_a.get_attribute_terms.return_value = iter([])
        api_a.create_attribute_term.side_effect = [{'id': 711, 'name': 'One'}, {'id': 712, 'name': 'Two'}]
        api_a.create_product.return_value = {'id': 1500, 'images': []}
        api_a.create_variation.side_effect = [{'id': 1501}, {'id': 1502}]

        api_b = MagicMock()
        api_b.get_attributes.return_value = iter([])
        api_b.create_attribute.return_value = {'id': 81, 'name': 'MultiStoreSize'}
        api_b.get_attribute_terms.return_value = iter([])
        api_b.create_attribute_term.side_effect = [{'id': 811, 'name': 'One'}, {'id': 812, 'name': 'Two'}]
        api_b.create_product.return_value = {'id': 2500, 'images': []}
        api_b.create_variation.side_effect = [{'id': 2501}, {'id': 2502}]

        with self._patch_api(api_a):
            self.instance._woo_export_products()
        with patch.object(type(store2), '_woo_api', return_value=api_b):
            store2._woo_export_products()

        self.assertEqual(api_a.create_product.call_args.args[0]['attributes'][0]['id'], 71)
        self.assertEqual(api_b.create_product.call_args.args[0]['attributes'][0]['id'], 81)
        self.assertEqual(
            self.env['kits.woo.attribute']._find(self.instance, odoo_attribute_id=attr.id).external_id,
            '71',
        )
        self.assertEqual(
            self.env['kits.woo.attribute']._find(store2, odoo_attribute_id=attr.id).external_id,
            '81',
        )

    # ------------------------------------------------------------------
    # 6. Variable product import: new option, new attribute, idempotency
    # ------------------------------------------------------------------

    def test_06_import_reconciles_new_option_and_new_attribute_without_duplicates(self):
        self.instance.woo_create_products = True
        woo_v1 = {
            'id': 3100,
            'name': 'Grow Shirt',
            'type': 'variable',
            'status': 'publish',
            'sku': '',
            'attributes': [
                {'id': 91, 'name': 'GrowSize', 'variation': True, 'options': ['S', 'M']},
            ],
            'variations': [
                {'id': 3101, 'sku': 'GS-S', 'regular_price': '20', 'attributes': [{'name': 'GrowSize', 'option': 'S'}]},
                {'id': 3102, 'sku': 'GS-M', 'regular_price': '20', 'attributes': [{'name': 'GrowSize', 'option': 'M'}]},
            ],
        }
        res1 = self.instance._woo_import_one_product(woo_v1, sync_images=False)
        self.assertEqual(res1, 'created')
        binding = self.env['kits.woo.product.binding']._find(self.instance, external_id='3100')
        tmpl = binding.product_tmpl_id
        self.assertEqual(len(tmpl.product_variant_ids), 2)

        # Import new option 'L' (plus different case 'growsize' / 's') on existing template!
        woo_v2 = {
            'id': 3100,
            'name': 'Grow Shirt',
            'type': 'variable',
            'status': 'publish',
            'sku': '',
            'attributes': [
                {'id': 91, 'name': 'growsize', 'variation': True, 'options': ['s', 'M', 'L']},
            ],
            'variations': [
                {'id': 3101, 'sku': 'GS-S', 'regular_price': '20', 'attributes': [{'name': 'growsize', 'option': 's'}]},
                {'id': 3102, 'sku': 'GS-M', 'regular_price': '20', 'attributes': [{'name': 'GrowSize', 'option': 'M'}]},
                {'id': 3103, 'sku': 'GS-L', 'regular_price': '22', 'attributes': [{'name': 'GrowSize', 'option': 'L'}]},
            ],
        }
        res2 = self.instance._woo_import_one_product(woo_v2, sync_images=False)
        self.assertEqual(res2, 'updated')
        self.assertEqual(len(tmpl.product_variant_ids), 3)
        self.assertEqual(set(tmpl.product_variant_ids.mapped('default_code')), {'GS-S', 'GS-M', 'GS-L'})
        # No duplicate attribute created for 'growsize'
        self.assertEqual(
            self.env['product.attribute'].search_count([('name', '=ilike', 'GrowSize')]),
            1,
        )

        # Repeated import creates ZERO duplicate variants or bindings
        self.instance._woo_import_one_product(woo_v2, sync_images=False)
        self.assertEqual(len(tmpl.product_variant_ids), 3)
        self.assertEqual(
            self.env['kits.woo.variant.binding'].search_count([
                ('instance_id', '=', self.instance.id),
                ('product_binding_id', '=', binding.id),
            ]),
            3,
        )

        # Newly introduced variation attribute 'GrowColor' on existing template
        woo_v3 = {
            'id': 3100,
            'name': 'Grow Shirt',
            'type': 'variable',
            'status': 'publish',
            'sku': '',
            'attributes': [
                {'id': 91, 'name': 'GrowSize', 'variation': True, 'options': ['S', 'M', 'L']},
                {'id': 92, 'name': 'GrowColor', 'variation': True, 'options': ['Black']},
            ],
            'variations': [
                {'id': 3101, 'sku': 'GS-S-BLK', 'regular_price': '20', 'attributes': [
                    {'name': 'GrowSize', 'option': 'S'}, {'name': 'GrowColor', 'option': 'Black'},
                ]},
                {'id': 3102, 'sku': 'GS-M-BLK', 'regular_price': '20', 'attributes': [
                    {'name': 'GrowSize', 'option': 'M'}, {'name': 'GrowColor', 'option': 'Black'},
                ]},
                {'id': 3103, 'sku': 'GS-L-BLK', 'regular_price': '22', 'attributes': [
                    {'name': 'GrowSize', 'option': 'L'}, {'name': 'GrowColor', 'option': 'Black'},
                ]},
            ],
        }
        res3 = self.instance._woo_import_one_product(woo_v3, sync_images=False)
        self.assertEqual(res3, 'updated')
        self.assertEqual(len(tmpl.attribute_line_ids), 2)
        self.assertEqual(len(tmpl.product_variant_ids), 3)
        self.assertEqual(
            self.env['kits.woo.variant.binding'].search_count([
                ('instance_id', '=', self.instance.id),
                ('product_binding_id', '=', binding.id),
            ]),
            3,
        )

    def test_07_import_rejects_invalid_variation_combination_safely(self):
        self.instance.woo_create_products = True
        woo_bad = {
            'id': 3200,
            'name': 'Bad Combo Shirt',
            'type': 'variable',
            'status': 'publish',
            'sku': '',
            'attributes': [
                {'name': 'BadSize', 'variation': True, 'options': ['S']},
            ],
            'variations': [
                # Variation references option 'XXL' not present on parent attributes
                {'id': 3201, 'sku': 'BAD-XXL', 'regular_price': '10', 'attributes': [
                    {'name': 'BadSize', 'option': 'XXL'},
                ]},
            ],
        }
        with self.assertRaises(UserError):
            self.instance._woo_import_one_product(woo_bad, sync_images=False)
        self.assertFalse(
            self.env['kits.woo.product.binding']._find(self.instance, external_id='3200')
        )

    # ------------------------------------------------------------------
    # 7. Attribute metadata import & API/partial failure safety
    # ------------------------------------------------------------------

    def test_08_attribute_import_updates_metadata_and_handles_partial_term_failure(self):
        api = MagicMock()
        api.get_attributes.return_value = iter([{
            'id': 95,
            'name': 'Finish',
            'slug': 'pa_finish',
            'type': 'button',
            'order_by': 'name',
            'has_archives': True,
        }])
        api.get_attribute_terms.return_value = iter([
            {'id': 951, 'name': 'Matte', 'slug': 'matte'},
        ])
        with self._patch_api(api):
            self.instance._woo_import_attributes()

        woo_attr = self.env['kits.woo.attribute']._find(self.instance, external_id='95')
        self.assertEqual(woo_attr.slug, 'pa_finish')
        self.assertEqual(woo_attr.display_type, 'button')
        self.assertEqual(woo_attr.order_by, 'name')
        self.assertTrue(woo_attr.has_archives)

        # Partial term export failure in Select mode: one term fails, sibling still syncs
        self.instance.woo_attribute_type = 'select'
        val_ok = self.env['product.attribute.value'].create({
            'name': 'Gloss', 'attribute_id': woo_attr.odoo_attribute_id.id,
        })
        val_fail = self.env['product.attribute.value'].create({
            'name': 'Satin', 'attribute_id': woo_attr.odoo_attribute_id.id,
        })

        def _create_term(attr_id, payload):
            if payload.get('name') == 'Satin':
                raise ConnectorAPIError('term 500', status_code=500)
            return {'id': 952, 'name': 'Gloss', 'slug': 'gloss'}

        api_exp = MagicMock()
        api_exp.get_attribute_terms.return_value = iter([
            {'id': 951, 'name': 'Matte', 'slug': 'matte'},
        ])
        api_exp.create_attribute_term.side_effect = _create_term

        synced = self.instance._woo_ensure_global_attribute_terms_for_export(
            woo_attr, val_ok | val_fail, api=api_exp,
        )
        self.assertEqual(len(synced), 1)
        self.assertEqual(synced.external_id, '952')
        self.assertTrue(
            self.env['kits.connector.log'].search([
                ('instance_id', '=', self.instance._kits_instance_ref()),
                ('status', '=', 'failure'),
                ('message', 'ilike', 'term 500'),
            ])
        )
