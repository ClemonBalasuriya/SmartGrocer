"""SmartGrocer - till screens.

Since 3.5 the screens live in smaller modules in gui/views/ (one per area).
This module re-exports everything, so `from smartgrocer.gui import screens; screens.POSScreen`
and every other existing use keep working unchanged."""

from __future__ import annotations

from .views.common import *  # noqa: F401,F403
from .views.common import (  # noqa: F401
    BaseScreen,
    DANGER_BTN,
    PRIMARY_BTN,
    SECONDARY_BTN,
    SUCCESS_BTN,
    SearchableDropdown,
    SuggestionBox,
    WARNING_BTN,
    _codes_for_ids,
    _logged_in_staff,
    _product_ids_from_codes,
    ask_manager_approval,
    fit_dialog,
    make_treeview,
    print_receipt_for,
    run_in_background,
    show_text_report,
    styled_button,
)
from .views.dashboard_screen import (  # noqa: F401
    DashboardScreen,
)
from .views.pos_screen import (  # noqa: F401
    POSScreen,
    prompt_split_payment,
)
from .views.inventory_screen import (  # noqa: F401
    InventoryScreen,
    _AddProductCtx,
    open_adjustment_requests,
    open_barcodes_dialog,
    open_bulk_price_dialog,
    open_delivery_dialog,
    open_expired_stock_dialog,
    open_import_dialog,
    open_labels_dialog,
    open_shelf_check_dialog,
    open_shelf_count_dialog,
    open_shelf_life_defaults_dialog,
    open_turnover_report,
    open_write_off_dialog,
)
from .views.analytics_screens import (  # noqa: F401
    BundlesScreen,
    ForecastingScreen,
    PromotionsScreen,
)
from .views.reports_screen import (  # noqa: F401
    NUMBERED_REPORT_OPTIONS,
    REPORT_OPTIONS,
    ReportsScreen,
    _strip_report_number,
    open_export_dialog,
)
from .views.customers_screen import (  # noqa: F401
    CustomersScreen,
    open_customer_registration_dialog,
)
from .views.offers_screens import (  # noqa: F401
    LoyaltyScreen,
    OffersScreen,
    PromoRulesScreen,
)
from .views.suppliers_screens import (  # noqa: F401
    PurchaseOrdersScreen,
    SuppliersScreen,
)
from .views.staff_screens import (  # noqa: F401
    ActivityLogScreen,
    StaffScreen,
    open_role_permissions_dialog,
)
from .views.network_screen import (  # noqa: F401
    NetworkScreen,
    _show_sync_review,
    open_backup_copy_settings,
    open_customer_display,
    open_encrypted_backup_dialog,
    open_field_test_report,
    open_forecast_masking_setting,
    open_printer_settings_dialog,
    open_research_export,
    open_scale_settings,
    open_setup_wizard,
    open_tax_settings_dialog,
    open_update_check,
)
from .views.cash_screens import (  # noqa: F401
    ExpensesScreen,
    open_cash_movement_dialog,
    open_shift_handover_dialog,
    open_x_report,
    open_z_report_picker,
)
from .views.kiosk_screen import (  # noqa: F401  (3.7)
    KioskWindow,
    open_kiosk,
)
