import json
import os
import time

# 简化版的VideoInit类，只包含必要的属性和方法
class VideoInit:
    header = {
        'authority': 'www.douyin.com',
        'accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.9',
        'accept-language': 'zh-CN,zh;q=0.9',
        'cache-control': 'max-age=0',
        'sec-ch-ua': '"Google Chrome";v="108", "Chromium";v="108", "Not=A?Brand";v="8"',
        'sec-ch-ua-mobile': '?0',
        'sec-ch-ua-platform': '"Windows"',
        'sec-fetch-dest': 'document',
        'sec-fetch-mode': 'navigate',
        'sec-fetch-site': 'same-origin',
        'upgrade-insecure-requests': '1',
        'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/108.0.0.0 Safari/537.36',
        'cookie': 'test_cookie_value'
    }
    url = 'https://test.example.com'

def test_update_config():
    print("测试UpdateConfig函数...")
    ini = VideoInit()
    ini.header['cookie'] = 'updated_test_cookie_value'
    
    # 导入并测试UpdateConfig函数
    import demo
    demo.UpdateConfig(ini)
    print("UpdateConfig测试完成!")

def test_update_download_list():
    print("测试UpdateDownloadList函数...")
    ini = VideoInit()
    ini.url = 'https://v.douyin.com/test123/'
    
    # 导入并测试UpdateDownloadList函数
    import demo
    demo.UpdateDownloadList(ini, "测试错误信息" + time.strftime('%Y-%m-%d', time.localtime(time.time())))
    print("UpdateDownloadList测试完成!")

def verify_config_json():
    print("验证config.json文件...")
    config_file = 'config/config.json'
    test_url = 'https://v.douyin.com/test123/'
    
    if os.path.exists(config_file):
        with open(config_file, 'r', encoding='utf-8') as f:
            config_data = json.load(f)
        
        # 检查cookie是否已更新
        if 'config' in config_data and 'DownloadSettings' in config_data['config']:
            cookie = config_data['config']['DownloadSettings'].get('cookie', '')
            print(f"Cookie长度: {len(cookie)}")
            if len(cookie) > 0:
                print("Cookie更新成功!")
            else:
                print("Cookie为空!")
        
        # 检查下载列表
        if 'download_list' in config_data:
            print(f"下载列表包含 {len(config_data['download_list'])} 个项目")
            for item in config_data['download_list']:
                if item.get('url') == test_url:
                    print(f"找到测试URL: {item}")
                    break
        else:
            print("未找到下载列表")
    else:
        print("config.json文件不存在!")

if __name__ == '__main__':
    test_update_config()
    test_update_download_list()
    verify_config_json()