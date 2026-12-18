# Các thao tác trình duyệt dùng lại khi kiểm thử assets.
from playwright.sync_api import Page, expect
from .base_page import BasePage

class HierarchyTemplatesPage(BasePage):
    # Khởi tạo HierarchyTemplatesPage từ page, base_url.
    def __init__(self, page: Page, base_url: str):
        super().__init__(page, base_url)

    # Mở trang cần kiểm thử.
    def go_to(self):
        self.navigate("/hierarchy-templates/")

    # Tạo mẫu phân cấp.
    def create_template(self, name, desc):
        self.page.click('button[onclick="openTemplateModal()"]')
        expect(self.page.locator('#template-modal')).to_be_visible()
        self.page.fill('#template-name', name)
        self.page.fill('#template-desc', desc)
        self.page.click('#btn-save-template')

class AssetCategoriesPage(BasePage):
    # Khởi tạo AssetCategoriesPage từ page, base_url.
    def __init__(self, page: Page, base_url: str):
        super().__init__(page, base_url)

    # Mở trang cần kiểm thử.
    def go_to(self):
        self.navigate("/asset-categories/")

    # Tạo nhóm tài sản.
    def create_category(self, name, desc):
        self.page.click('button[onclick="openModal()"]')
        expect(self.page.locator('#unified-modal')).to_be_visible()
        self.page.fill('#item-name', name)
        self.page.fill('#item-desc', desc)
        self.page.click('#btn-save')

class AssetsPage(BasePage):
    # Khởi tạo AssetsPage từ page, base_url.
    def __init__(self, page: Page, base_url: str):
        super().__init__(page, base_url)

    # Mở trang cần kiểm thử.
    def go_to(self):
        self.navigate("/assets/")

    # Nhập hồ sơ tài sản mới.
    def create_asset(self, name, model, serial):
        self.page.click('button[onclick="openAssetModal()"]')
        expect(self.page.locator('#asset-modal')).to_be_visible()
        self.page.fill('#asset-name', name)
        self.page.fill('#asset-model', model)
        self.page.fill('#asset-serial', serial)
        # Assuming we can just save it directly
        self.page.click('#btn-save-asset')
        
    # Ghi số đo cho tài sản đang chọn.
    def add_meter_reading(self, asset_name, reading_value):
        # Select the asset in the left tree
        self.page.locator(f'.tree-node:has-text("{asset_name}")').first.click()
        
        # Click Add Reading in the Details Panel
        self.page.click('button[title="Add Meter Reading"]')
        self.page.fill('#meter-reading-value', str(reading_value))
        self.page.fill('#meter-reading-unit', "Hours")
        self.page.click('#btn-save-reading')
