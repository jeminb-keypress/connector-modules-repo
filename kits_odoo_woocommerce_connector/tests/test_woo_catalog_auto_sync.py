# -*- coding: utf-8 -*-
"""Automatic category/tag sync before product import/export."""

from unittest.mock import MagicMock, patch

from odoo.exceptions import UserError, ValidationError
from odoo.fields import Command
from odoo.tests import tagged

from odoo.addons.kits_odoo_base_connector.services.exceptions import ConnectorAPIError

from .common import WooConnectorCommon


@tagged('post_install', '-at_install', 'kits_woo')
class TestWooCatalogAutoSync(WooConnectorCommon):

    def _make_other_instance(self):
        return self.env['kits.woo.instance'].create({
            'name': 'Other Auto Sync Store',
            'platform_type': 'woocommerce',
            'company_id': self.company.id,
            'base_url': 'https://other-auto.example.test',
            'woo_consumer_key': 'ck_other_auto',
            'woo_consumer_secret': 'cs_other_auto',
            'state': 'connected',
            'warehouse_id': self.warehouse.id if self.warehouse else False,
            'woo_import_images': False,
        })

    def _use_catalog(self, api, *, categories=None, tags=None):
        if categories is not None:
            api.get_categories.side_effect = None
            api.get_categories.return_value = iter(categories)
        if tags is not None:
            api.get_tags.side_effect = None
            api.get_tags.return_value = iter(tags)

    # ------------------------------------------------------------------
    # Import matching
    # ------------------------------------------------------------------

    def test_find_category_by_slug_same_store_only(self):
        local = self.env['kits.woo.category'].create({
            'instance_id': self.instance.id,
            'name': 'Laptops',
            'slug': 'laptops',
        })
        other = self._make_other_instance()
        self.env['kits.woo.category'].create({
            'instance_id': other.id,
            'name': 'Laptops',
            'slug': 'laptops',
        })
        found = self.env['kits.woo.category']._find(self.instance, slug='LAPTOPS')
        self.assertEqual(found, local)
        self.assertFalse(
            self.env['kits.woo.category']._find(self.instance, slug='missing'),
        )

    def test_find_tag_external_id_then_slug_then_name(self):
        tag = self.env['kits.woo.tag'].create({
            'instance_id': self.instance.id,
            'name': 'Featured',
            'slug': 'featured',
            'external_id': '17',
            'sync_state': 'synced',
        })
        Tag = self.env['kits.woo.tag']
        self.assertEqual(Tag._find(self.instance, external_id='17'), tag)
        pending = self.env['kits.woo.tag'].create({
            'instance_id': self.instance.id,
            'name': 'Summer',
            'slug': 'summer-sale',
        })
        self.assertEqual(Tag._find(self.instance, slug='summer-sale'), pending)
        self.assertEqual(Tag._find(self.instance, name='Summer'), pending)

    def test_ensure_category_matches_slug_and_links_external_id(self):
        pending = self.env['kits.woo.category'].create({
            'instance_id': self.instance.id,
            'name': 'Electronics Local',
            'slug': 'electronics',
        })
        found = self.instance._woo_ensure_woo_categories([{
            'id': 16,
            'name': 'Electronics',
            'slug': 'electronics',
            'parent': 0,
        }])
        self.assertEqual(found, pending)
        self.assertEqual(pending.external_id, '16')
        self.assertTrue(pending.exists_in_store)
        self.assertEqual(pending.export_status, 'exported')

    def test_ensure_tag_creates_from_product_payload(self):
        found = self.instance._woo_ensure_woo_tags([{
            'id': 22,
            'name': 'New Tag',
            'slug': 'new-tag',
        }])
        self.assertEqual(len(found), 1)
        self.assertEqual(found.external_id, '22')
        self.assertEqual(found.slug, 'new-tag')
        self.assertTrue(found.exists_in_store)
        # No native product.tag created
        self.assertFalse(self.env['product.tag'].search([('name', '=', 'New Tag')]))

    def test_ensure_no_cross_store_slug_match(self):
        other = self._make_other_instance()
        foreign = self.env['kits.woo.category'].create({
            'instance_id': other.id,
            'name': 'Shared Slug',
            'slug': 'shared-slug',
        })
        found = self.instance._woo_ensure_woo_categories([{
            'id': 50,
            'name': 'Shared Slug',
            'slug': 'shared-slug',
            'parent': 0,
        }])
        self.assertTrue(found)
        self.assertNotEqual(found, foreign)
        self.assertEqual(found.instance_id, self.instance)
        self.assertEqual(found.external_id, '50')

    def test_import_prerequisites_failure_blocks_product_import(self):
        api = MagicMock()
        api.get_categories.side_effect = RuntimeError('catalog down')
        with self._patch_api(api):
            with self.assertRaises(UserError):
                self.instance._woo_sync_catalog_prerequisites()

    # ------------------------------------------------------------------
    # Export preparation
    # ------------------------------------------------------------------

    def test_export_prepares_assigned_pending_parents_and_tags(self):
        root = self.env['kits.woo.category'].create({
            'instance_id': self.instance.id,
            'name': 'Electronics',
            'slug': 'electronics',
        })
        child = self.env['kits.woo.category'].create({
            'instance_id': self.instance.id,
            'name': 'Laptops',
            'slug': 'laptops',
            'parent_id': root.id,
        })
        unrelated = self.env['kits.woo.category'].create({
            'instance_id': self.instance.id,
            'name': 'Unrelated Pending',
            'slug': 'unrelated-pending',
        })
        tag = self.env['kits.woo.tag'].create({
            'instance_id': self.instance.id,
            'name': 'Featured',
            'slug': 'featured',
        })
        unrelated_tag = self.env['kits.woo.tag'].create({
            'instance_id': self.instance.id,
            'name': 'Unused Tag',
            'slug': 'unused-tag',
        })
        template = self.env['product.template'].create({
            'name': 'Laptop Pro',
            'type': 'consu',
            'default_code': 'LAP-AUTO-1',
            'list_price': 99,
            'woo_instance_ids': [Command.set([self.instance.id])],
        })
        binding = self.env['kits.woo.product.binding'].create({
            'instance_id': self.instance.id,
            'product_tmpl_id': template.id,
            'title': 'Laptop Pro',
            'exists_in_store': False,
            'sync_state': 'not_synced',
            'woo_category_ids': [Command.set([child.id])],
            'woo_tag_ids': [Command.set([tag.id])],
        })

        api = MagicMock()
        api.create_category.side_effect = [
            {'id': 100, 'slug': 'electronics'},
            {'id': 101, 'slug': 'laptops'},
        ]
        api.create_tag.return_value = {'id': 200, 'slug': 'featured'}
        api.create_product.return_value = {'id': 9001, 'type': 'simple'}

        with self._patch_api(api):
            self._use_catalog(api, categories=[], tags=[])
            summary = self.instance._woo_export_products()

        self.assertIn('created=1', summary)
        self.assertEqual(root.external_id, '100')
        self.assertEqual(child.external_id, '101')
        self.assertEqual(tag.external_id, '200')
        self.assertFalse(unrelated.external_id)
        self.assertFalse(unrelated_tag.external_id)
        self.assertEqual(api.create_category.call_count, 2)
        self.assertEqual(api.create_tag.call_count, 1)
        # Parent before child
        first_payload = api.create_category.call_args_list[0][0][0]
        self.assertEqual(first_payload.get('name'), 'Electronics')
        second_payload = api.create_category.call_args_list[1][0][0]
        self.assertEqual(second_payload.get('parent'), 100)
        product_payload = api.create_product.call_args[0][0]
        self.assertEqual(product_payload['categories'], [{'id': 101}])
        self.assertEqual(product_payload['tags'], [{'id': 200}])
        binding.invalidate_recordset()
        self.assertEqual(binding.external_id, '9001')

    def test_export_blocks_product_with_failed_category_continues_sibling(self):
        good_cat = self.env['kits.woo.category'].create({
            'instance_id': self.instance.id,
            'name': 'Good Cat',
            'slug': 'good-cat',
            'external_id': '44',
            'sync_state': 'synced',
        })
        bad_cat = self.env['kits.woo.category'].create({
            'instance_id': self.instance.id,
            'name': 'Bad Cat',
            'slug': 'bad-cat',
        })
        good = self.env['product.template'].create({
            'name': 'Good Product',
            'type': 'consu',
            'default_code': 'GOOD-1',
            'list_price': 10,
            'woo_instance_ids': [Command.set([self.instance.id])],
        })
        bad = self.env['product.template'].create({
            'name': 'Bad Product',
            'type': 'consu',
            'default_code': 'BAD-1',
            'list_price': 10,
            'woo_instance_ids': [Command.set([self.instance.id])],
        })
        self.env['kits.woo.product.binding'].create({
            'instance_id': self.instance.id,
            'product_tmpl_id': good.id,
            'title': 'Good Product',
            'exists_in_store': False,
            'sync_state': 'not_synced',
            'woo_category_ids': [Command.set([good_cat.id])],
        })
        self.env['kits.woo.product.binding'].create({
            'instance_id': self.instance.id,
            'product_tmpl_id': bad.id,
            'title': 'Bad Product',
            'exists_in_store': False,
            'sync_state': 'not_synced',
            'woo_category_ids': [Command.set([bad_cat.id])],
        })

        api = MagicMock()
        api.create_category.side_effect = RuntimeError('Woo category create failed')
        api.create_product.return_value = {'id': 8001, 'type': 'simple'}

        with self._patch_api(api):
            self._use_catalog(api, categories=[], tags=[])
            summary = self.instance._woo_export_products()

        self.assertIn('created=1', summary)
        self.assertIn('failed=1', summary)
        self.assertFalse(bad_cat.external_id)
        good_binding = self.env['kits.woo.product.binding']._find(
            self.instance, odoo_record_id=good.id,
        )
        self.assertEqual(good_binding.external_id, '8001')

    def test_payload_validation_rejects_missing_parent_external_id(self):
        parent = self.env['kits.woo.category'].create({
            'instance_id': self.instance.id,
            'name': 'Parent Missing',
            'slug': 'parent-missing',
        })
        child = self.env['kits.woo.category'].create({
            'instance_id': self.instance.id,
            'name': 'Child Ok',
            'slug': 'child-ok',
            'parent_id': parent.id,
            'external_id': '77',
            'sync_state': 'synced',
        })
        template = self.env['product.template'].create({
            'name': 'Needs Parent',
            'type': 'consu',
            'list_price': 5,
        })
        binding = self.env['kits.woo.product.binding'].create({
            'instance_id': self.instance.id,
            'product_tmpl_id': template.id,
            'external_id': '701',
            'title': 'Needs Parent',
            'woo_category_ids': [Command.set([child.id])],
        })
        with self.assertRaises(UserError) as err:
            self.instance._woo_validate_binding_catalog_for_export(binding, template)
        self.assertIn('Parent Missing', str(err.exception))

    def test_price_only_update_skips_catalog_prep(self):
        template = self.env['product.template'].create({
            'name': 'Price Only',
            'type': 'consu',
            'default_code': 'PRICE-1',
            'list_price': 12,
            'woo_instance_ids': [Command.set([self.instance.id])],
        })
        self.env['kits.woo.product.binding'].create({
            'instance_id': self.instance.id,
            'product_tmpl_id': template.id,
            'external_id': '555',
            'title': 'Price Only',
        })
        api = MagicMock()
        api.update_product.return_value = {'id': 555}
        api.get_categories = MagicMock(side_effect=AssertionError('should not sync'))
        job = self.env['kits.connector.sync.job'].create({
            'name': 'price only',
            'instance_id': f'kits.woo.instance,{self.instance.id}',
            'job_type': 'woo_export_products',
            'state': 'pending',
            'payload': {
                'template_ids': [template.id],
                'update_groups': ['price'],
            },
        })
        with self._patch_api(api):
            summary = self.instance._woo_export_products(job=job)
        self.assertIn('updated=1', summary)
        api.get_categories.assert_not_called()

    def test_import_does_not_steal_external_id_from_slug_collision(self):
        """Id match wins; slug of an already-exported row is never stolen."""
        owner = self.env['kits.woo.category'].create({
            'instance_id': self.instance.id,
            'name': 'Owner Cat',
            'slug': 'owner-cat',
            'external_id': '88',
            'sync_state': 'synced',
        })
        pending = self.env['kits.woo.category'].create({
            'instance_id': self.instance.id,
            'name': 'Pending Same Remote',
            'slug': 'pending-same-remote',
        })
        # External id already owned → resolve returns owner, not pending.
        resolved = self.instance._woo_resolve_local_category(
            woo_id=88, slug='pending-same-remote',
        )
        self.assertEqual(resolved, owner)
        # Slug row that already has a different external id must not be linked.
        taken = self.env['kits.woo.category'].create({
            'instance_id': self.instance.id,
            'name': 'Taken Slug',
            'slug': 'taken-slug',
            'external_id': '50',
            'sync_state': 'synced',
        })
        self.assertFalse(
            self.instance._woo_resolve_local_category(woo_id=99, slug='taken-slug')
        )
        # Import id 88 with pending's slug: update owner, leave pending untouched.
        result = self.instance._woo_import_one_category({
            'id': 88,
            'name': 'Owner Cat Remote',
            'slug': 'pending-same-remote',
            'parent': 0,
        })
        self.assertEqual(result, 'updated')
        owner.invalidate_recordset()
        pending.invalidate_recordset()
        self.assertEqual(owner.external_id, '88')
        self.assertEqual(owner.name, 'Owner Cat Remote')
        self.assertFalse(pending.external_id)
        self.assertEqual(taken.external_id, '50')

    def test_import_incomplete_payload_preserves_parent(self):
        parent = self.env['kits.woo.category'].create({
            'instance_id': self.instance.id,
            'name': 'Keep Parent',
            'slug': 'keep-parent',
            'external_id': '70',
            'sync_state': 'synced',
        })
        child = self.env['kits.woo.category'].create({
            'instance_id': self.instance.id,
            'name': 'Keep Child',
            'slug': 'keep-child',
            'parent_id': parent.id,
            'external_id': '71',
            'sync_state': 'synced',
        })
        # Product-style payload without parent key must not clear hierarchy.
        self.instance._woo_import_one_category({
            'id': 71,
            'name': 'Keep Child',
            'slug': 'keep-child',
        })
        child.invalidate_recordset()
        self.assertEqual(child.parent_id, parent)

    def test_false_string_external_id_normalized(self):
        cat = self.env['kits.woo.category'].create({
            'instance_id': self.instance.id,
            'name': 'Bad Ext',
            'slug': 'bad-ext',
        })
        cat.write({'external_id': 'False'})
        self.assertFalse(cat.external_id)
        self.assertFalse(cat._kits_is_exported())

    def test_validate_error_includes_sku(self):
        pending = self.env['kits.woo.category'].create({
            'instance_id': self.instance.id,
            'name': 'Still Pending',
            'slug': 'still-pending-sku',
        })
        template = self.env['product.template'].create({
            'name': 'Blue Shirt',
            'type': 'consu',
            'default_code': 'SHIRT-001',
            'list_price': 10,
        })
        binding = self.env['kits.woo.product.binding'].create({
            'instance_id': self.instance.id,
            'product_tmpl_id': template.id,
            'external_id': '801',
            'title': 'Blue Shirt',
            'woo_category_ids': [Command.set([pending.id])],
        })
        with self.assertRaises(UserError) as err:
            self.instance._woo_validate_binding_catalog_for_export(binding, template)
        msg = str(err.exception)
        self.assertIn('SHIRT-001', msg)
        self.assertIn('Still Pending', msg)

    # ------------------------------------------------------------------
    # Emipro-like category workflow coverage
    # ------------------------------------------------------------------

    def test_export_auto_maps_and_creates_nested_native_category_chain(self):
        """Native 3-level category chain auto-maps, creates parent-first, and assigns ID."""
        Category = self.env['product.category']
        lvl1 = Category.create({'name': 'Home Living', 'parent_id': False})
        lvl2 = Category.create({'name': 'Office Space', 'parent_id': lvl1.id})
        lvl3 = Category.create({'name': 'Ergonomic Chairs', 'parent_id': lvl2.id})

        template = self.env['product.template'].create({
            'name': 'Mesh Chair',
            'type': 'consu',
            'default_code': 'CHAIR-EMIPRO-1',
            'list_price': 199,
            'categ_id': lvl3.id,
            'woo_instance_ids': [Command.set([self.instance.id])],
        })

        api = MagicMock()
        api.create_category.side_effect = [
            {'id': 301, 'slug': 'home-living'},
            {'id': 302, 'slug': 'office-space'},
            {'id': 303, 'slug': 'ergonomic-chairs'},
        ]
        api.create_product.return_value = {'id': 9101, 'type': 'simple'}

        with self._patch_api(api):
            self._use_catalog(api, categories=[], tags=[])
            summary = self.instance._woo_export_products()

        self.assertIn('created=1', summary)
        self.assertIn('failed=0', summary)
        self.assertEqual(api.create_category.call_count, 3)
        calls = [c.args[0] for c in api.create_category.call_args_list]
        self.assertEqual(calls[0]['name'], 'Home Living')
        self.assertEqual(calls[0]['parent'], 0)
        self.assertEqual(calls[1]['name'], 'Office Space')
        self.assertEqual(calls[1]['parent'], 301)
        self.assertEqual(calls[2]['name'], 'Ergonomic Chairs')
        self.assertEqual(calls[2]['parent'], 302)

        prod_payload = api.create_product.call_args.args[0]
        self.assertEqual(prod_payload['categories'], [{'id': 303}])

        WooCat = self.env['kits.woo.category']
        c3 = WooCat._find(self.instance, external_id='303')
        self.assertEqual(c3.name, 'Ergonomic Chairs')
        self.assertEqual(c3.parent_id.external_id, '302')
        self.assertEqual(c3.parent_id.parent_id.external_id, '301')
        self.assertEqual(c3.sync_state, 'synced')
        self.assertTrue(c3.exists_in_store)

        # Repeated export reuses saved Woo IDs without calling create_category again.
        api.create_category.reset_mock()
        api.update_product.return_value = {'id': 9101, 'type': 'simple'}
        with self._patch_api(api):
            self._use_catalog(api, categories=[
                {'id': 301, 'name': 'Home Living', 'slug': 'home-living', 'parent': 0},
                {'id': 302, 'name': 'Office Space', 'slug': 'office-space', 'parent': 301},
                {'id': 303, 'name': 'Ergonomic Chairs', 'slug': 'ergonomic-chairs', 'parent': 302},
            ], tags=[])
            summary2 = self.instance._woo_export_products()
        self.assertIn('updated=1', summary2)
        api.create_category.assert_not_called()
        self.assertEqual(api.update_product.call_args.args[1]['categories'], [{'id': 303}])

    def test_export_reconciles_existing_remote_category_unmapped_locally_without_slug(self):
        """Pending local category without slug links to matching remote (name+parent) without duplicate."""
        Category = self.env['product.category']
        root = Category.create({'name': 'Furniture Sync', 'parent_id': False})
        child = Category.create({'name': 'Office Sync', 'parent_id': root.id})

        template = self.env['product.template'].create({
            'name': 'Desk Organizer',
            'type': 'consu',
            'default_code': 'DESK-REC-1',
            'list_price': 45,
            'categ_id': child.id,
            'woo_instance_ids': [Command.set([self.instance.id])],
        })

        # Simulate pre-existing unexported local rows with no slug/external_id.
        local_root = self.env['kits.woo.category'].create({
            'instance_id': self.instance.id,
            'name': 'Furniture Sync',
            'odoo_category_id': root.id,
        })
        local_child = self.env['kits.woo.category'].create({
            'instance_id': self.instance.id,
            'name': 'Office Sync',
            'parent_id': local_root.id,
            'odoo_category_id': child.id,
        })

        api = MagicMock()
        api.create_category.side_effect = AssertionError('must not create duplicate category')
        api.create_product.return_value = {'id': 9102, 'type': 'simple'}

        with self._patch_api(api):
            self._use_catalog(api, categories=[
                {'id': 23, 'name': 'Furniture Sync', 'slug': 'furniture-sync', 'parent': 0},
                {'id': 24, 'name': 'Office Sync', 'slug': 'office-sync', 'parent': 23},
            ], tags=[])
            summary = self.instance._woo_export_products()

        self.assertIn('created=1', summary)
        self.assertIn('failed=0', summary)
        local_root.invalidate_recordset()
        local_child.invalidate_recordset()
        self.assertEqual(local_root.external_id, '23')
        self.assertEqual(local_root.slug, 'furniture-sync')
        self.assertEqual(local_child.external_id, '24')
        self.assertEqual(local_child.slug, 'office-sync')
        self.assertEqual(local_child.sync_state, 'synced')
        self.assertEqual(api.create_product.call_args.args[0]['categories'], [{'id': 24}])

    def test_export_multiple_assigned_categories_mixed_mapped_and_missing(self):
        """Product with multiple categories reuses mapped ones and creates missing ones."""
        mapped = self.env['kits.woo.category'].create({
            'instance_id': self.instance.id,
            'name': 'Already Mapped',
            'slug': 'already-mapped',
            'external_id': '401',
            'sync_state': 'synced',
        })
        parent_new = self.env['kits.woo.category'].create({
            'instance_id': self.instance.id,
            'name': 'New Parent',
            'slug': 'new-parent',
        })
        child_new = self.env['kits.woo.category'].create({
            'instance_id': self.instance.id,
            'name': 'New Child',
            'slug': 'new-child',
            'parent_id': parent_new.id,
        })
        template = self.env['product.template'].create({
            'name': 'Multi Cat Item',
            'type': 'consu',
            'default_code': 'MULTI-CAT-1',
            'list_price': 25,
            'woo_instance_ids': [Command.set([self.instance.id])],
        })
        self.env['kits.woo.product.binding'].create({
            'instance_id': self.instance.id,
            'product_tmpl_id': template.id,
            'title': 'Multi Cat Item',
            'exists_in_store': False,
            'sync_state': 'not_synced',
            'woo_category_ids': [Command.set([mapped.id, child_new.id])],
        })

        api = MagicMock()
        api.create_category.side_effect = [
            {'id': 402, 'slug': 'new-parent'},
            {'id': 403, 'slug': 'new-child'},
        ]
        api.create_product.return_value = {'id': 9103, 'type': 'simple'}

        with self._patch_api(api):
            self._use_catalog(api, categories=[
                {'id': 401, 'name': 'Already Mapped', 'slug': 'already-mapped', 'parent': 0},
            ], tags=[])
            summary = self.instance._woo_export_products()

        self.assertIn('created=1', summary)
        self.assertEqual(api.create_category.call_count, 2)
        sent_ids = sorted(c['id'] for c in api.create_product.call_args.args[0]['categories'])
        self.assertEqual(sent_ids, [401, 403])

    def test_same_leaf_category_name_allowed_under_different_parents(self):
        """Distinct parents can share a child category name; duplicate sibling name rejected."""
        WooCat = self.env['kits.woo.category']
        men = WooCat.create({'instance_id': self.instance.id, 'name': 'Men', 'slug': 'men'})
        women = WooCat.create({'instance_id': self.instance.id, 'name': 'Women', 'slug': 'women'})
        men_shoes = WooCat.create({
            'instance_id': self.instance.id,
            'name': 'Shoes',
            'slug': 'men-shoes',
            'parent_id': men.id,
        })
        women_shoes = WooCat.create({
            'instance_id': self.instance.id,
            'name': 'Shoes',
            'slug': 'women-shoes',
            'parent_id': women.id,
        })
        self.assertNotEqual(men_shoes, women_shoes)
        with self.assertRaises(ValidationError):
            WooCat.create({
                'instance_id': self.instance.id,
                'name': ' shoes ',
                'slug': 'men-shoes-dup',
                'parent_id': men.id,
            })

    def test_term_exists_reconciles_remote_category_without_duplicate(self):
        """Direct export reconciles Woo term_exists conflict by resource_id or slug/name."""
        pending = self.env['kits.woo.category'].create({
            'instance_id': self.instance.id,
            'name': 'Existing Remote',
            'slug': 'existing-remote',
        })
        err = ConnectorAPIError(
            'HTTP 400 calling /products/categories',
            details='{"code":"term_exists","message":"Already exists","data":{"status":400,"resource_id":512}}',
            status_code=400,
        )
        api = MagicMock()
        api.create_category.side_effect = err
        api.get_category.return_value = {
            'id': 512,
            'name': 'Existing Remote',
            'slug': 'existing-remote',
            'parent': 0,
        }

        with self._patch_api(api):
            summary = self.instance._woo_export_selected_categories(pending)

        self.assertIn('updated=1', summary)
        self.assertIn('failed=0', summary)
        pending.invalidate_recordset()
        self.assertEqual(pending.external_id, '512')
        self.assertEqual(pending.sync_state, 'synced')
        self.assertTrue(pending.exists_in_store)

    def test_term_exists_does_not_steal_external_id_owned_by_other_local_category(self):
        """If remote resource_id already belongs to another local row, reconciliation refuses."""
        self.env['kits.woo.category'].create({
            'instance_id': self.instance.id,
            'name': 'Original Owner',
            'slug': 'original-owner',
            'external_id': '600',
            'sync_state': 'synced',
        })
        pending = self.env['kits.woo.category'].create({
            'instance_id': self.instance.id,
            'name': 'Conflicting Pending',
            'slug': 'conflicting-pending',
        })
        err = ConnectorAPIError(
            'HTTP 400 calling /products/categories',
            details='{"code":"term_exists","data":{"status":400,"resource_id":600}}',
            status_code=400,
        )
        api = MagicMock()
        api.create_category.side_effect = err
        api.get_category.return_value = {'id': 600, 'name': 'Original Owner', 'slug': 'original-owner', 'parent': 0}

        with self._patch_api(api):
            summary = self.instance._woo_export_selected_categories(pending)

        self.assertIn('failed=1', summary)
        pending.invalidate_recordset()
        self.assertFalse(pending.external_id)
        self.assertEqual(pending.sync_state, 'error')

    def test_multi_store_category_mappings_remain_isolated(self):
        """Same Odoo product and native category get separate Woo category IDs per store."""
        other = self._make_other_instance()
        native = self.env['product.category'].create({'name': 'Shared Native Cat', 'parent_id': False})
        template = self.env['product.template'].create({
            'name': 'Dual Store Product',
            'type': 'consu',
            'default_code': 'DUAL-CAT-1',
            'list_price': 50,
            'categ_id': native.id,
            'woo_instance_ids': [Command.set([self.instance.id, other.id])],
        })

        api_a = MagicMock()
        api_a.create_category.return_value = {'id': 701, 'slug': 'shared-native-cat'}
        api_a.create_product.return_value = {'id': 9701, 'type': 'simple'}
        with self._patch_api(api_a):
            self._use_catalog(api_a, categories=[], tags=[])
            self.instance._woo_export_products()

        api_b = MagicMock()
        api_b.create_category.return_value = {'id': 801, 'slug': 'shared-native-cat'}
        api_b.create_product.return_value = {'id': 9801, 'type': 'simple'}
        self._stub_catalog_api(api_b)
        self._use_catalog(api_b, categories=[], tags=[])
        with patch.object(type(other), '_woo_api', return_value=api_b):
            other._woo_export_products()

        self.assertEqual(api_a.create_product.call_args.args[0]['categories'], [{'id': 701}])
        self.assertEqual(api_b.create_product.call_args.args[0]['categories'], [{'id': 801}])
        WooCat = self.env['kits.woo.category']
        self.assertEqual(WooCat._find(self.instance, external_id='701').instance_id, self.instance)
        self.assertEqual(WooCat._find(other, external_id='801').instance_id, other)
        self.assertFalse(WooCat._find(self.instance, external_id='801'))
        self.assertFalse(WooCat._find(other, external_id='701'))

    def test_topological_import_3_levels_out_of_order_ids(self):
        """3-level remote categories with non-monotonic IDs import parents first without extra fetches."""
        api = MagicMock()
        api.get_category.side_effect = AssertionError('should not need extra get_category calls')
        with self._patch_api(api):
            self._use_catalog(api, categories=[
                {'id': 5, 'name': 'Leaf Level', 'slug': 'leaf-level', 'parent': 20},
                {'id': 20, 'name': 'Mid Level', 'slug': 'mid-level', 'parent': 99},
                {'id': 99, 'name': 'Root Level', 'slug': 'root-level', 'parent': 0},
            ])
            summary = self.instance._woo_import_categories()
        self.assertIn('created=3', summary)
        self.assertIn('failed=0', summary)
        WooCat = self.env['kits.woo.category']
        leaf = WooCat._find(self.instance, external_id='5')
        self.assertEqual(leaf.parent_id.external_id, '20')
        self.assertEqual(leaf.parent_id.parent_id.external_id, '99')
