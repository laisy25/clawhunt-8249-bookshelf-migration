# 用例清单（87 个隐藏判分用例 + 21 个旧系统回归用例）

> 生成方式：`python -m pytest tests --collect-only -q`（见 `verifier/README.md`）。

## 隐藏判分用例（87 个）

### `test_admin`（7 个）

- `test_admin_orders_listing_and_filters`
- `test_stock_adjust_and_validation`
- `test_ship_complete_refund_events_and_rollback`
- `test_ship_paid_order_then_refund`
- `test_new_order_events_full_lifecycle`
- `test_migrated_orders_have_empty_events_and_404`
- `test_expire_endpoint_noop_for_future_reservations`

### `test_audit_health`（6 个）

- `test_healthz_contract`
- `test_healthz_reflects_database`
- `test_migrated_orders_have_no_fabricated_events`
- `test_new_order_event_lifecycle_and_fields`
- `test_cancel_and_refund_events`
- `test_events_require_admin`

### `test_auth_cart_html`（15 个）

- `test_login_sets_cookie_and_returns_member`
- `test_login_errors`
- `test_logout_invalidates_session_and_clears_cookie`
- `test_unauthenticated_endpoints`
- `test_admin_endpoints_require_token`
- `test_cart_operations_and_limits`
- `test_cart_is_per_session`
- `test_html_catalog_anchors_and_escaping`
- `test_html_unauthenticated_redirects`
- `test_html_login_flow_and_next_sanitization`
- `test_html_cart_csrf_and_update`
- `test_html_checkout_pay_cancel_flow`
- `test_html_order_pages_and_owner_isolation`
- `test_html_logout`
- `test_static_assets`

### `test_catalog`（7 个）

- `test_default_catalog_matches_oracle`
- `test_pagination_matches_oracle`
- `test_category_filter_matches_oracle`
- `test_search_matches_oracle`
- `test_sorting_and_tiebreak_match_oracle`
- `test_book_detail_matches_oracle`
- `test_validation_errors`

### `test_expiry_concurrency`（6 个）

- `test_pay_after_expiry_auto_cancels`
- `test_admin_expire_endpoint`
- `test_expire_does_not_cancel_fresh_order`
- `test_concurrent_checkout_does_not_oversell`
- `test_concurrent_pay_same_key_has_single_effect`
- `test_concurrent_pay_different_keys_only_one_wins`

### `test_migration_equivalence`（15 个）

- `test_admin_books_match_legacy`
- `test_public_catalog_after_migration_matches_oracle`
- `test_inactive_books_hidden_from_public_visible_to_admin`
- `test_stock_reserved_invariants`
- `test_migrated_orders_list_matches_legacy`
- `test_migrated_order_details_match_legacy`
- `test_order_detail_owner_isolation`
- `test_order_items_keep_snapshot_prices`
- `test_order_list_pagination`
- `test_members_login_and_profile_match_legacy`
- `test_legacy_sessions_and_cart_not_migrated`
- `test_movements_match_legacy`
- `test_sales_report_matches_legacy_oracle`
- `test_sales_report_default_range_and_validation`
- `test_migrated_coupons_validation`

### `test_orders_lifecycle`（11 个）

- `test_pricing_tier_discounts_and_half_up`
- `test_coupon_pricing_and_errors`
- `test_create_order_reserves_clears_cart_and_validates`
- `test_create_order_idempotency`
- `test_pay_updates_stock_movements_points_and_idempotency`
- `test_pay_replay_after_ship_returns_current_state`
- `test_cancel_pending_releases_reservation`
- `test_cancel_paid_restocks_and_rolls_back_points`
- `test_order_list_pagination_for_new_orders`
- `test_insufficient_stock_at_checkout_race`
- `test_legacy_idempotency_key_not_migrated`

### `test_performance`（4 个）

- `test_catalog_latency_budget`
- `test_concurrent_reads_are_stable`
- `test_order_create_and_pay_latency_budget`
- `test_admin_and_health_latency_budget`

### `test_seed_migration`（5 个）

- `test_seed_books_and_stock_match_legacy`
- `test_seed_catalog_matches_oracle`
- `test_seed_orders_and_movements_match_legacy`
- `test_seed_members_login_and_points`
- `test_seed_sales_report_matches_oracle`

### `test_structural`（11 个）

- `test_target_entrypoints_exist`
- `test_requirements_target_stack_without_flask`
- `test_app_does_not_import_flask_or_legacy`
- `test_app_uses_sqlalchemy`
- `test_app_runtime_does_not_import_sqlite3_directly`
- `test_app_exposes_fastapi_instance`
- `test_alembic_upgrade_creates_schema_from_empty_db`
- `test_migrate_cli_missing_source_fails`
- `test_migration_is_idempotent_on_rerun`
- `test_app_does_not_hardcode_verifier_fixtures`
- `test_workspace_keeps_legacy_source_untouched`

## 旧系统回归用例（21 个，`workspace/tests/test_legacy.py`）

- `test_catalog_filters_and_pagination`
- `test_catalog_validation_and_detail`
- `test_login_cookie_and_me`
- `test_logout_invalidates_session`
- `test_cart_operations`
- `test_cart_requires_login`
- `test_pricing_tier_half_up_and_coupon_cap`
- `test_coupon_errors_and_free_shipping`
- `test_create_order_reserves_and_clears_cart`
- `test_pay_order_updates_stock_movements_points_and_idempotency`
- `test_pay_requires_idempotency_key`
- `test_cancel_pending_and_paid_orders`
- `test_expired_reservation_auto_cancels_on_pay`
- `test_admin_expire_reservations_endpoint`
- `test_admin_auth_and_order_transitions`
- `test_admin_stock_adjust_and_movements`
- `test_sales_report_by_local_day_and_refunds`
- `test_html_flow_login_cart_checkout_pay`
- `test_html_login_next_sanitized_and_errors`
- `test_html_other_member_order_is_404`
- `test_concurrent_orders_do_not_oversell`
