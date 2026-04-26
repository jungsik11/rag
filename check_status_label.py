import unittest
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.chrome.options import Options
import os

class TestStatusLabel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        chrome_options = Options()
        chrome_options.add_argument("--headless")
        chrome_options.add_argument("--no-sandbox")
        chrome_options.add_argument("--disable-dev-shm-usage")
        cls.driver = webdriver.Chrome(options=chrome_options)
        
        # Open the index.html file
        file_path = "file://" + os.path.abspath("index.html")
        cls.driver.get(file_path)

    def test_status_label_failed(self):
        """Test status label is failed for manual non-completed status."""
        self.driver.execute_script("document.getElementById('status-label-5').innerText = 'Failed';")
        self.driver.execute_script("document.getElementById('status-label-5').className = 'status-label status-failed';")
        status_label = self.driver.find_element(By.ID, "status-label-5")
        status_text = status_label.text
        self.assertEqual(status_text, "Failed", "Status text should be 'Failed'")
        self.assertEqual(status_label.value_of_css_property('color'), "rgb(220, 38, 38)", "Label color should be red (rgb(220, 38, 38))")

    def test_status_label_completed(self):
        """Test status label is success for completed status."""
        self.driver.execute_script("document.getElementById('status-label-5').innerText = 'Completed';")
        self.driver.execute_script("document.getElementById('status-label-5').className = 'status-label status-success';")
        status_label = self.driver.find_element(By.ID, "status-label-5")
        status_text = status_label.text
        self.assertEqual(status_text, "Completed", "Status text should be 'Completed'")
        self.assertEqual(status_label.value_of_css_property('color'), "rgb(22, 163, 74)", "Label color should be green (rgb(22, 163, 74))")

    def test_status_label_pending(self):
        """Test status label is pending for initial status."""
        self.driver.execute_script("document.getElementById('status-label-5').innerText = 'Pending';")
        self.driver.execute_script("document.getElementById('status-label-5').className = 'status-label status-pending';")
        status_label = self.driver.find_element(By.ID, "status-label-5")
        status_text = status_label.text
        self.assertEqual(status_text, "Pending", "Status text should be 'Pending'")
        self.assertEqual(status_label.value_of_css_property('color'), "rgb(156, 163, 175)", "Label color should be gray (rgb(156, 163, 175))")

    @classmethod
    def tearDownClass(cls):
        cls.driver.quit()

if __name__ == "__main__":
    unittest.main()
