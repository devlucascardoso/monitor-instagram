import os
import time
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

def setup_driver():
    chrome_options = Options()
    chrome_options.add_argument("--headless")
    chrome_options.add_argument("--no-sandbox")
    chrome_options.add_argument("--disable-dev-shm-usage")
    chrome_options.add_argument("user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
    return webdriver.Chrome(options=chrome_options)

driver = setup_driver()
try:
    print("Acessando anonyig...")
    driver.get("https://anonyig.com/en1/")
    print(f"Título da página: {driver.title}")
    
    input_field = WebDriverWait(driver, 10).until(EC.presence_of_element_located((By.TAG_NAME, "input")))
    print("Campo de busca encontrado.")
    input_field.send_keys("example_profile")
    input_field.submit()
    print("Busca enviada.")
    
    # Aguarda um pouco e tira um print do console/estado
    time.sleep(10)
    print(f"URL atual: {driver.current_url}")
    
    buttons = driver.find_elements(By.TAG_NAME, "button")
    print(f"Botões encontrados: {[b.text for b in buttons]}")
    
    links = driver.find_elements(By.TAG_NAME, "a")
    download_links = [l.get_attribute("href") for l in links if "Download" in l.text]
    print(f"Links de download: {len(download_links)}")
    for link in download_links[:3]:
        print(f"Link: {link}")

finally:
    driver.quit()
