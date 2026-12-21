globalThis.VG2_MANIFEST = {
  "upstream_revision": "8dd96238c67c134cfd0fe96305264089b00b62ed",
  "source": "vinted_mcp/mcp_server.py",
  "note": "Read-only signature inventory, not executable schemas; Context is server-injected, not user input. All capabilities disabled for live execution.",
  "capabilities": [
    {
      "name": "session_status",
      "kind": "read",
      "signature": "",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "local"
    },
    {
      "name": "whoami",
      "kind": "read",
      "signature": "",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "account"
    },
    {
      "name": "search",
      "kind": "read",
      "signature": "text: str = \"\", catalog_ids: Optional[list[int]] = None, brand_ids: Optional[list[int]] = None, conditions: Optional[list[Condition]] = None, size_ids: Optional[list[int]] = None, color_ids: Optional[list[int]] = None, attributes: Optional[dict[str, list[int]]] = None, price_from: Optional[float] = None, price_to: Optional[float] = None, order: Order = \"relevance\", pages: int = 1, per_page: int = 24, include_shipping: bool = False,",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "public"
    },
    {
      "name": "search_filters",
      "kind": "read",
      "signature": "text: str = \"\", catalog_ids: Optional[list[int]] = None, filter_code: Optional[str] = None, filter_search: str = \"\"",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "public"
    },
    {
      "name": "suggest",
      "kind": "read",
      "signature": "text: str",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "public"
    },
    {
      "name": "list_categories",
      "kind": "read",
      "signature": "query: Optional[str] = None, leaves_only: bool = False, limit: int = 50",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "public"
    },
    {
      "name": "suggest_category",
      "kind": "read",
      "signature": "text: str",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "public"
    },
    {
      "name": "find_brand",
      "kind": "read",
      "signature": "keyword: str, category_id: Optional[int] = None",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "public"
    },
    {
      "name": "find_city",
      "kind": "read",
      "signature": "name: str, country_id: Optional[int] = None",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "account"
    },
    {
      "name": "listing_options",
      "kind": "read",
      "signature": "catalog_id: int",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "account"
    },
    {
      "name": "get_item",
      "kind": "read",
      "signature": "item: str",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "public"
    },
    {
      "name": "similar_items",
      "kind": "read",
      "signature": "item: str, same_seller: bool = False",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "public"
    },
    {
      "name": "get_seller",
      "kind": "read",
      "signature": "user_id: str, include_reviews: bool = False, include_items: bool = False",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "public"
    },
    {
      "name": "seller_items",
      "kind": "read",
      "signature": "user_id: str, pages: int = 1, limit: int = 40",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "public"
    },
    {
      "name": "my_items",
      "kind": "read",
      "signature": "page: int = 1, per_page: int = 40",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "account"
    },
    {
      "name": "list_favorites",
      "kind": "read",
      "signature": "page: int = 1, per_page: int = 40",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "account"
    },
    {
      "name": "list_inbox",
      "kind": "read",
      "signature": "page: int = 1, per_page: int = 20",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "account"
    },
    {
      "name": "get_conversation",
      "kind": "read",
      "signature": "conversation_id: str, raw: bool = True",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "account"
    },
    {
      "name": "get_offer_status",
      "kind": "read",
      "signature": "conversation_id: str",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "account"
    },
    {
      "name": "list_item_likers",
      "kind": "read",
      "signature": "item: Optional[str] = None",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "account"
    },
    {
      "name": "item_stats",
      "kind": "read",
      "signature": "item: str",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "account"
    },
    {
      "name": "unread_count",
      "kind": "read",
      "signature": "",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "account"
    },
    {
      "name": "list_notifications",
      "kind": "read",
      "signature": "page: int = 1, per_page: int = 20",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "account"
    },
    {
      "name": "list_purchases",
      "kind": "read",
      "signature": "status: OrderStatus = \"in_progress\", page: int = 1",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "account"
    },
    {
      "name": "list_sales",
      "kind": "read",
      "signature": "status: OrderStatus = \"in_progress\", page: int = 1",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "account"
    },
    {
      "name": "get_transaction",
      "kind": "read",
      "signature": "transaction_id: int",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "account"
    },
    {
      "name": "wallet",
      "kind": "read",
      "signature": "",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "account"
    },
    {
      "name": "list_saved_searches",
      "kind": "read",
      "signature": "",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "account"
    },
    {
      "name": "get_offer_constraints",
      "kind": "read",
      "signature": "item: str, price: float",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "account"
    },
    {
      "name": "set_favorite",
      "kind": "write",
      "signature": "item_id: str, favorited: bool",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "disabled"
    },
    {
      "name": "toggle_follow",
      "kind": "write",
      "signature": "user: str",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "disabled"
    },
    {
      "name": "send_message",
      "kind": "write",
      "signature": "text: str = \"\", conversation_id: Optional[str] = None, item: Optional[str] = None, photo_paths: Optional[list[str]] = None, photo_urls: Optional[list[str]] = None",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "disabled"
    },
    {
      "name": "send_offer",
      "kind": "write",
      "signature": "item: str, price: float, transaction_id: Optional[int] = None",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "disabled"
    },
    {
      "name": "respond_offer",
      "kind": "write",
      "signature": "transaction_id: int, offer_request_id: int, accept: bool",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "disabled"
    },
    {
      "name": "counter_offer",
      "kind": "write",
      "signature": "transaction_id: int, price: float",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "disabled"
    },
    {
      "name": "offer_to_liker",
      "kind": "write",
      "signature": "item: str, user: str, price: Optional[float] = None, message: Optional[str] = None",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "disabled"
    },
    {
      "name": "message_all_likers",
      "kind": "automation",
      "signature": "message: str, item: Optional[str] = None, price: Optional[float] = None, discount_percent: Optional[float] = None, dry_run: bool = True,",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "disabled"
    },
    {
      "name": "mark_conversation_read",
      "kind": "write",
      "signature": "conversation_id: str",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "disabled"
    },
    {
      "name": "delete_message",
      "kind": "write",
      "signature": "conversation_id: str, message_id: str",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "disabled"
    },
    {
      "name": "delete_conversation",
      "kind": "write",
      "signature": "conversation_id: str",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "disabled"
    },
    {
      "name": "publish_item",
      "kind": "write",
      "signature": "title: str, description: str, price: float, catalog_id: int, condition: Condition, photo_paths: Optional[list[str]] = None, brand_id: Optional[int] = None, brand: Optional[str] = None, size_id: Optional[int] = None, color_ids: Optional[list[int]] = None, package_size_id: Optional[int] = None, attributes: Optional[dict[str, list[int]]] = None, draft: bool = False, photo_ids: Optional[list[int]] = None, upload_session_id: Optional[str] = None, measurement_width: Optional[float] = None, measurement_length: Optional[float] = None, photo_urls: Optional[list[str]] = None,",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "disabled"
    },
    {
      "name": "publish_draft",
      "kind": "write",
      "signature": "draft_id: int, price: Optional[float] = None, title: Optional[str] = None, description: Optional[str] = None",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "disabled"
    },
    {
      "name": "update_draft",
      "kind": "write",
      "signature": "draft_id: int, title: Optional[str] = None, description: Optional[str] = None, price: Optional[float] = None, condition: Optional[Condition] = None, catalog_id: Optional[int] = None, brand_id: Optional[int] = None, brand: Optional[str] = None, size_id: Optional[int] = None, color_ids: Optional[list[int]] = None, package_size_id: Optional[int] = None, attributes: Optional[dict[str, list[int]]] = None, photo_paths: Optional[list[str]] = None, measurement_width: Optional[float] = None, measurement_length: Optional[float] = None, photo_urls: Optional[list[str]] = None,",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "disabled"
    },
    {
      "name": "edit_item",
      "kind": "write",
      "signature": "item: str, title: Optional[str] = None, description: Optional[str] = None, price: Optional[float] = None, condition: Optional[Condition] = None, catalog_id: Optional[int] = None, brand_id: Optional[int] = None, brand: Optional[str] = None, size_id: Optional[int] = None, color_ids: Optional[list[int]] = None, package_size_id: Optional[int] = None, attributes: Optional[dict[str, list[int]]] = None, photo_paths: Optional[list[str]] = None, measurement_width: Optional[float] = None, measurement_length: Optional[float] = None, photo_urls: Optional[list[str]] = None,",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "disabled"
    },
    {
      "name": "pause_item",
      "kind": "write",
      "signature": "item: str, paused: bool = True",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "disabled"
    },
    {
      "name": "reserve_item",
      "kind": "write",
      "signature": "transaction_id: Optional[int] = None, item: Optional[str] = None, reserved: bool = True",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "disabled"
    },
    {
      "name": "delete_item",
      "kind": "write",
      "signature": "item: str",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "disabled"
    },
    {
      "name": "delete_draft",
      "kind": "write",
      "signature": "draft_id: int",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "disabled"
    },
    {
      "name": "save_search",
      "kind": "write",
      "signature": "search_id: int, saved: bool = True",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "disabled"
    },
    {
      "name": "update_profile",
      "kind": "write",
      "signature": "about: Optional[str] = None, city: Optional[str] = None, city_id: Optional[int] = None, show_city: Optional[bool] = None, photo_path: Optional[str] = None, real_name: Optional[str] = None, photo_url: Optional[str] = None",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "disabled"
    },
    {
      "name": "block_user",
      "kind": "write",
      "signature": "user: str, blocked: bool = True",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "disabled"
    },
    {
      "name": "set_holiday_mode",
      "kind": "write",
      "signature": "on: bool",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "disabled"
    },
    {
      "name": "set_bundle_discounts",
      "kind": "write",
      "signature": "enabled: bool, tiers: Optional[dict[int, float]] = None",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "disabled"
    },
    {
      "name": "listing_from_photos",
      "kind": "automation",
      "signature": "photo_paths: Optional[list[str]] = None, title: Optional[str] = None, description: Optional[str] = None, brand: Optional[str] = None, condition: Optional[Condition] = None, catalog_id: Optional[int] = None, photo_urls: Optional[list[str]] = None,",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "disabled"
    },
    {
      "name": "negotiate_offer",
      "kind": "automation",
      "signature": "conversation_id: str, floor: float, steps: int = 3, dry_run: bool = True, messages: Optional[dict[str, str]] = None",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "disabled"
    },
    {
      "name": "relist_item",
      "kind": "automation",
      "signature": "item: str, photo_paths: Optional[list[str]] = None, price: Optional[float] = None, title: Optional[str] = None, description: Optional[str] = None, dry_run: bool = True",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "disabled"
    },
    {
      "name": "pickup_points",
      "kind": "checkout",
      "signature": "item: str, latitude: float, longitude: float",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "disabled"
    },
    {
      "name": "checkout_prepare",
      "kind": "checkout",
      "signature": "item: str, shipping: Shipping = \"auto\", pickup_point: Optional[str] = None, latitude: Optional[float] = None, longitude: Optional[float] = None",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "disabled"
    },
    {
      "name": "checkout_pay",
      "kind": "checkout",
      "signature": "purchase_id: str, ctx: Context",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "disabled"
    },
    {
      "name": "checkout_status",
      "kind": "checkout",
      "signature": "purchase_id: Optional[str] = None",
      "mode": "SANDBOX_PREVIEW_ONLY",
      "live": false,
      "access_scope": "disabled"
    }
  ]
};
