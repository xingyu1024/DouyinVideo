# -*- coding: utf-8 -*-
"""
【遗留实现，已不再作为入口】

当前入口是 app/main.py（交互菜单 + 命令行），业务逻辑在 core/services/download_service.py。
本文件保留仅用于对照与回退：

    - 串行下载、print 输出、直接读写配置文件
    - 想回到旧版：把本文件复制回项目根目录，python demo.py

差异摘要（新版相对本文件）：
    - 配置与下载清单改存 SQLite（core/storage.py）
    - 下载改为多线程，线程数可配置（core/downloader.py）
    - 输出改为 TaskContext 抽象，终端只是其中一种实现（adapters/terminal_context.py）
    - 停止信号接上了此前从未使用的 stopFlag（core/cancel.py）

版本说明：
    - 基于原 TikTokVideo.py 重新实现
    - 使用 Playwright 替换 Selenium 进行浏览器自动化
    - 2024-12-15: Initial version using Playwright
"""

import json
import os
import platform
import re
import sys
import time
import traceback
import urllib.parse
from urllib.parse import urlparse
import configparser
import requests
import chardet
from retrying import retry
from playwright.sync_api import sync_playwright, expect, TimeoutError as PlaywrightTimeoutError
from core.storage import get_db, ConfigDB
from core.url_parser import parse_share_text, with_query_param
from rich.progress import (
    Progress,
    BarColumn,
    TextColumn,
    TimeRemainingColumn,
    TransferSpeedColumn,
    DownloadColumn,
    TaskProgressColumn,
    TimeElapsedColumn,
)

class BaseError(ValueError):
    pass

class NoneDataError(BaseError):
    pass

class TimeoutException(BaseError):
    pass

class VideoInit:
    # 初始化游标
    max_cursor = 0
    # 初始化视频数量
    video_count = 0
    # 成功下载的视频数量
    success = 0
    # 失败下载的视频数量
    error = 0
    # 数据加载失败的次数
    noneDataError = 0
    # 停止标记
    stopFlag = 0

    # 初始化类型
    video = 0
    image = 0
    url = ''
    path = ''
    fileSize = 0
    downloaded = 0

    # Playwright 对象
    playwright = None
    browser = None
    context = None
    page = None

    # 文件、图集文件夹命名变量
    authorName = 'none'
    desc = 'none'
    descAll = 'none'
    id = ''
    createTime = ''
    resolutionWidth = 1
    resolutionHeight = 1
    basename = 'none'
    ratio = 'none'
    dateTimeFormat = 'yyyyMMddHHmmss'
    descLength = 50
    videoName = '%authorName_%desc_%id'
    imageName = '%basename'
    imageAlbumName = '%authorName_%desc_%id'

    # 下载配置
    userAvatarDownload = 0
    videoCoverDownload = 0
    videoMusicDownload = 0
    videoDescDownload = 0
    imageMusicDownload = 0
    imageDescDownload = 0
    quickDownload = 1
    frontpageOnly = 0
    forceBestQuality = 0
    initURL = 'none'

    # 全局请求头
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
    }

    # 初始化文件夹
    def __init__(self):
        # 判断文件夹是否存在
        if not os.path.exists('video'):
            os.mkdir('video')
        if not os.path.exists('video/主页'):
            os.mkdir('video/主页')
        if not os.path.exists('video/喜欢'):
            os.mkdir('video/喜欢')
        if not os.path.exists('video/合集'):
            os.mkdir('video/合集')
        if not os.path.exists('video/收藏'):
            os.mkdir('video/收藏')
        self._db = None
        self.get_config()
        self.responses_queue = [] # 使用队列模拟 Selenium 的性能日志

    def get_config(self):
        """优先从 SQLite 配置库读取；库不可用时回退到旧的 ini/json。"""
        try:
            self._db = get_db()
            name_rule = self._db.get_name_rule()
            self.dateTimeFormat = name_rule['datetime_format']
            self.descLength = int(name_rule['desc_length'])
            self.videoName = name_rule['video_name']
            self.imageName = name_rule['image_name']
            self.imageAlbumName = name_rule['image_album_name']

            settings = self._db.get_download_settings()
            self.userAvatarDownload = settings['user_avatar_download']
            self.videoCoverDownload = settings['video_cover_download']
            self.videoMusicDownload = settings['video_music_download']
            self.videoDescDownload = settings['video_desc_download']
            self.imageMusicDownload = settings['image_music_download']
            self.imageDescDownload = settings['image_desc_download']
            self.quickDownload = settings['quick_download']
            self.frontpageOnly = settings['frontpage_only']
            self.forceBestQuality = settings['force_best_quality']
            self.initURL = settings['init_url']
            # header 里仍保持 Playwright 需要的 JSON 字符串形式
            self.header['cookie'] = self._db.get_cookies_json()
            return
        except Exception as e:
            print(f'读取 SQLite 配置失败，回退旧配置文件: {e}')
        self._load_legacy_config()

    def _load_legacy_config(self):
        """旧版配置读取（config.json / config.ini），仅在数据库不可用时兜底。"""
        # 首先检查新的config.json文件
        if os.path.exists('config/config.json'):
            try:
                with open('config/config.json', 'r', encoding='utf-8') as f:
                    config_data = json.load(f)
                
                # 读取配置文件的命名规则
                if 'config' in config_data and 'NameRule' in config_data['config']:
                    name_rule = config_data['config']['NameRule']
                    self.dateTimeFormat = name_rule.get('datetimeformat', self.dateTimeFormat)
                    self.descLength = name_rule.get('desclength', self.descLength)
                    self.videoName = name_rule.get('videoname', self.videoName)
                    self.imageName = name_rule.get('imagename', self.imageName)
                    self.imageAlbumName = name_rule.get('imagealbumname', self.imageAlbumName)
                
                # 读取下载设置
                if 'config' in config_data and 'DownloadSettings' in config_data['config']:
                    download_settings = config_data['config']['DownloadSettings']
                    self.userAvatarDownload = download_settings.get('useravatardownload', self.userAvatarDownload)
                    self.videoCoverDownload = download_settings.get('videocoverdownload', self.videoCoverDownload)
                    self.videoMusicDownload = download_settings.get('videomusicdownload', self.videoMusicDownload)
                    self.videoDescDownload = download_settings.get('videodescdownload', self.videoDescDownload)
                    self.imageMusicDownload = download_settings.get('imagemusicdownload', self.imageMusicDownload)
                    self.imageDescDownload = download_settings.get('imagedescdownload', self.imageDescDownload)
                    self.quickDownload = download_settings.get('quickdownload', self.quickDownload)
                    self.frontpageOnly = download_settings.get('frontpageonly', self.frontpageOnly)
                    self.forceBestQuality = download_settings.get('forcebestquality', self.forceBestQuality)
                    self.initURL = download_settings.get('initurl', self.initURL)
                    # 使用空字符串作为默认值，避免KeyError
                    self.header['cookie'] = download_settings.get('cookie', '')
            except Exception as e:
                print(f"Error reading config.json: {e}")
        # 如果config.json不存在，则回退到旧的config.ini文件
        elif os.path.exists('config.ini'):
            #判断配置文件格式
            with open('config.ini', 'rb') as f:
                rawdata = f.read()
            result = chardet.detect(rawdata)
            encodingresult = result['encoding']

            # 转换配置文件格式
            if encodingresult and encodingresult.lower() != 'utf-8':
                try:
                    with open('config.ini', 'r', encoding=encodingresult) as f:
                        config_content = f.read()
                    utf8_content = config_content.encode('utf-8')
                    with open('config.ini', 'wb') as f:
                        f.write(utf8_content)
                except Exception as e:
                    print(f"Warning: Failed to convert config.ini encoding: {e}")

            # 读取配置文件的命名规则
            cf = configparser.RawConfigParser()
            cf.read('config.ini', encoding='utf-8')
            try:
                self.dateTimeFormat = cf.get('NameRule', 'dateTimeFormat')
                self.descLength = int(cf.get('NameRule', 'descLength'))
                self.videoName = cf.get('NameRule', 'videoName')
                self.imageName = cf.get('NameRule', 'imageName')
                self.imageAlbumName = cf.get('NameRule', 'imageAlbumName')
                self.userAvatarDownload = int(cf.get('DownloadSettings', 'userAvatarDownload'))
                self.videoCoverDownload = int(cf.get('DownloadSettings', 'videoCoverDownload'))
                self.videoMusicDownload = int(cf.get('DownloadSettings', 'videoMusicDownload'))
                self.videoDescDownload = int(cf.get('DownloadSettings', 'videoDescDownload'))
                self.imageMusicDownload = int(cf.get('DownloadSettings', 'imageMusicDownload'))
                self.imageDescDownload = int(cf.get('DownloadSettings', 'imageDescDownload'))
                self.quickDownload = int(cf.get('DownloadSettings', 'quickDownload'))
                self.frontpageOnly = int(cf.get('DownloadSettings', 'frontpageOnly'))
                self.forceBestQuality = int(cf.get('DownloadSettings', 'forceBestQuality'))
                self.initURL = cf.get('DownloadSettings', 'initURL')
                self.header['cookie'] = cf.get('DownloadSettings', 'cookie')
            except Exception as e:
                print(f"Error reading config.ini: {e}")

    # 链接重定向
    def redirect(self, url):
        response = requests.get(url, headers=self.header)
        return response.url

    # 获取sec_uid
    @staticmethod
    def get_sec_uid(url):
        try:
            return url.split('user/')[1].split('?')[0]
        except IndexError:
            return None

    # 获取mix_id
    @staticmethod
    def get_mix_id(url):
        try:
            return url.split('detail/')[1].split('/')[0]
        except IndexError:
            return None

    # 特殊字符处理
    @staticmethod
    def replace(title):
        if not title:
            return ""
        title = title.replace('\\', '')
        title = title.replace('/', '')
        title = title.replace(':', '')
        title = title.replace('*', '')
        title = title.replace('?', '')
        title = title.replace('"', '')
        title = title.replace('<', '')
        title = title.replace('>', '')
        title = title.replace('|', '')
        title = title.replace(' ', '')
        title = title.replace('.', '')
        title = title.replace('\n', '')
        return title

    # 判断是视频还是图集
    @staticmethod
    def is_video(data):
        try:
            if 'download_addr' in data['video'] or data.get('images', "") is None:
                return True
        except KeyError:
            return False
        return False

    # 结束输出
    def end(self):
        print('=====================================================')
        print('* 全部作品下载完成')
        print(f'* 作品总数：{self.video_count}')
        print(f'* 成功下载：{self.success}')
        print(f'* 失败下载：{self.error}')
        print('=====================================================')
        # 数据重置
        self.max_cursor = 0
        self.video_count = 0
        self.success = 0
        self.error = 0
        self.video = 0
        self.image = 0
        
        if self.page:
            try:
                self.page.goto('about:blank')
            except:
                pass

    def close(self):
        if self.context:
            self.context.close()
        if self.browser:
            self.browser.close()
        if self.playwright:
            self.playwright.stop()


# 初始化浏览器
def InitBrowser(ini):
    if ini.browser is None:
        print('*****************  初始化浏览器  *********************')
        ini.playwright = sync_playwright().start()
        # 可以在此处切换无头模式。默认为 False 以满足典型的爬取需求（以及视觉调试）
        # 但要求说"在无头和非无头模式下测试脚本"。
        # 我们暂时将其设置为 False（可见），因为它是交互式的（登录扫描）。
        
        executable_path = os.path.abspath("./browsers/chromium-1200/chrome-win64/chrome.exe")
        if not os.path.exists(executable_path):
             print(f"Warning: Executable not found at {executable_path}. Playwright might try to use default path.")

        ini.browser = ini.playwright.chromium.launch(
            headless=False, 
            executable_path=executable_path,
            args=['--disable-blink-features=AutomationControlled']
        )
        
        # 如果可用，加载 cookies
        cookies = []
        if ini.header.get('cookie'):
            try:
                # Playwright 需要 cookie 对象列表。
                # 如果配置中的 cookie 字符串是 JSON 列表，我们对其进行解析。
                # 如果是原始 cookie 字符串 (key=value; ...)，我们可能需要以不同方式解析。
                # 原始代码执行了 json.loads(ini.header['cookie'])，所以我们假设它是 JSON。
                cookies_list = json.loads(ini.header['cookie'])
                # Playwright cookies 需要 'name', 'value', 'domain', 'path'。
                # 如果缺少，我们需要确保正确设置域。
                for c in cookies_list:
                    if 'domain' not in c:
                        c['domain'] = '.douyin.com'
                    if 'path' not in c:
                        c['path'] = '/'
                    cookies.append(c)
            except Exception as e:
                print(f"Error parsing cookies: {e}")

        ini.context = ini.browser.new_context(
            user_agent=ini.header['user-agent'],
            viewport={'width': 1280, 'height': 800}
        )
        
        if cookies:
            try:
                ini.context.add_cookies(cookies)
                print('*****************  检测存在cookie，尝试加载cookie登录  *********************')
            except Exception as e:
                print(f"Error adding cookies: {e}")

        ini.page = ini.context.new_page()

        # 捕获所有网络响应以模拟 Selenium 的性能日志
        def handle_response(response):
            if response.status == 200:
                ini.responses_queue.append(response)
        
        ini.page.on("response", handle_response)

        # 添加初始化脚本以避免检测
        ini.page.add_init_script("""
            Object.defineProperty(navigator, 'webdriver', {
                get: () => undefined
            });
        """)

        try:
            if cookies:
                ini.page.goto('https://www.douyin.com/user/self')
                time.sleep(2)
            else:
                ini.page.goto('https://www.douyin.com/user/self')
                print('*****************  请打开「抖音APP」扫描二维码登录，在60s内完成扫码登录账号  *********************')
                try:
                    ini.page.wait_for_function("document.title.includes('- 抖音')", timeout=60000)
                except PlaywrightTimeoutError:
                    print("登录或者人机校验超时，请重试。")
                    raise TimeoutException("登录超时")

            ini.page.goto(ini.initURL if ini.initURL != 'none' else 'https://www.douyin.com/')
            time.sleep(2)
            
            print('*****************  如出现验证码，请配合完成人机验证  *********************')
            try:
                ini.page.wait_for_function("document.title.includes('- 抖音')", timeout=60000)
            except PlaywrightTimeoutError:
                 print("登录或者人机校验超时。")
            
            GetCookies(ini)
            ini.page.goto('about:blank')
            print('*****************  浏览器准备完毕  *********************')

        except Exception as e:
            print(f"Browser initialization failed: {e}")
            raise e

# 抓取cookies
def GetCookies(ini):
    print('*****************  正在更新cookie  *********************')
    try:
        ini.header['Referer'] = ini.url
        cookies = ini.context.cookies()
        ini.header['cookie'] = json.dumps(cookies)
        UpdateConfig(ini)
        
        # 同时也更新请求头字符串
        resCookie = ''
        for cookie in cookies:
             resCookie += f"{cookie['name']}={cookie['value']};"
        ini.header['cookie'] = resCookie
    except Exception as e:
        print(f"GetCookies error: {e}")

# 更新配置 (现写入 SQLite 数据库)
def UpdateConfig(ini):
    try:
        db = getattr(ini, '_db', None) or get_db()
        # GetCookies 传入的是 Playwright 的 JSON 列表，也兼容 name=value; 形式
        cookies = ConfigDB.parse_cookie_text(ini.header.get('cookie', '') or '')
        if not cookies:
            print('未解析到有效 cookie，跳过更新')
            return
        count = db.save_cookies(cookies)
        print(f'Cookie 已更新到数据库（{count} 条）：{db.db_path}')
    except Exception as e:
        print(f"UpdateConfig error: {e}")

# 更新下载列表 (现写入 SQLite 数据库)
def UpdateDownloadList(ini, error_text):
    try:
        db = getattr(ini, '_db', None) or get_db()
        if db.mark_download_error(ini.url, error_text):
            print(f"已在下载列表中记录地址 '{ini.url}' 的错误：{error_text}")
    except Exception as e:
        print(f"UpdateDownloadList error: {e}")

# 抓取首页script[crossorigin="anonymous"]的用户数据
def GetFrontPageUserData(ini):
    print('*****************  正在处理首页数据，请勿操作  *********************')
    try:
        # 检查错误页面
        # Playwright 等效于查找元素
        error_page = ini.page.query_selector('div[data-e2e="error-page"]')
        if error_page:
            error_text = error_page.inner_text()
            if "账号已被封禁" in error_text:
                UpdateDownloadList(ini, "账号已被封禁" + time.strftime('%Y-%m-%d', time.localtime(time.time())))
                return None
            elif "用户不存在" in error_text:
                UpdateDownloadList(ini, "用户不存在" + time.strftime('%Y-%m-%d', time.localtime(time.time())))
                return None
        
        # 获取脚本数据
        # 我们需要找到 script 标签。
        # 原始: soup.select('script[crossorigin="anonymous"]')[-2]
        # 在 Playwright 中我们可以执行 JS 来获取它。
        data = ini.page.evaluate("""() => {
            const scripts = document.querySelectorAll('script[crossorigin="anonymous"]');
            if (scripts.length >= 2) {
                return scripts[scripts.length - 2].innerText;
            }
            return null;
        }""")
        
        if data:
             # 原始代码: json.loads(json.loads(soup...text[19:-1])[1][18:-2])
             # 它似乎处理一些特定的编码或包装。
             # data 可能是 "window.SSR_RENDER_DATA = { ... }" 或类似的。
             # 让我们看看切片索引: [19:-1] 建议去除前缀和后缀。
             # 然后 json.loads。然后 [1][18:-2]。
             # 这非常脆弱且特定于当时的抖音结构。
             # 我将尝试使用相同的切片。
             try:
                 inner_json = json.loads(data[19:-1])
                 # 原始代码期望此 json 顶层是一个列表/元组？
                 # json.loads(...)[1] -> 访问第二个元素。
                 final_data = json.loads(inner_json[1][18:-2])
                 return final_data
             except Exception as e:
                 print(f"Data parsing error: {e}. Data snippet: {data[:50]}...")
                 # 回退: 尝试查找 RENDER_DATA
                 render_data = ini.page.evaluate("document.getElementById('RENDER_DATA') ? document.getElementById('RENDER_DATA').innerText : null")
                 if render_data:
                     return json.loads(urllib.parse.unquote(render_data))
                 raise e
        else:
            return None

    except Exception as e:
        print('*****************  首页页面数据加载异常，重新加载页面！  *********************')
        # raise NoneDataError('首页页面数据加载异常，重新加载页面')
        # 为避免 NoneDataError 循环导入或未定义（实际已定义），仅打印错误信息。
        print(f"错误详情: {e}")
        return None

# 获取浏览器里相应URL的数据包并解析下载
def DownloadByURL(ini, urlcontent):
    print('*****************   开始下载作品，采集过程中浏览器不能最小化，可以不置顶  *********************')
    
    # 下载循环
    while True:
        # 获取当前捕获的响应并清除队列（模拟 get_log）
        # 我们对列表进行快照并在原子上清除它（GIL 主要保护我们，但列表替换更安全）
        # 但是，由于回调在主线程（Playwright sync）中运行，我们可以直接弹出所有。
        # 实际上，让我们直接切片并清除。
        
        current_responses = list(ini.responses_queue)
        ini.responses_queue.clear()
        
        # 过滤与 urlcontent 匹配的响应
        matched_responses = [res for res in current_responses if urlcontent in res.url]

        # 检查捕获的响应
        if ini.error > 5:
            ini.end()
            ini.quickDownload = 0
            print('*****************  连续6次未获取到数据，重新加载页面！  *********************')
            raise NoneDataError('连续6次未获取到数据')

        if matched_responses:
            print('获取到' + str(len(matched_responses)) + '组数据，解析下载中')
            ini.error = 0 # 成功时重置错误计数
            
            # 处理所有当前捕获的响应
            for response in matched_responses:
                try:
                    # print(f"Processing: {response.url}")
                    data = response.body()
                    aweme_list = json.loads(data)
                    
                    has_more = aweme_list.get('has_more', False)
                    aweme_list_data = aweme_list.get('aweme_list', [])
                    
                    DownloadAweme(ini, aweme_list_data)
                    
                    if ini.frontpageOnly:
                        print('*****************  已配置只下载主页视频，后续内容跳过  *********************')
                        ini.end()
                        return

                    if ini.quickDownload:
                        if ini.downloaded:
                            print('*****************  已下载完最近更新视频，后续内容跳过  *********************')
                            ini.end()
                            return
                    
                    if not has_more:
                        print('*****************  没有更多视频了  *********************')
                        ini.end()
                        return

                except Exception as e:
                    print(f'本组数据解析失败，自动跳过:{e}')
                    continue
            
            print('新作品下载完成，将继续滚动屏幕，加载作品，程序检测到新作品后会开始下载')
        
        else:
            print('未获取到数据，尝试重新获取！')
            
            # 滚动以触发更多数据（匹配 TikTokVideo.py 逻辑）
            try:
                # 滚动到用户信息
                # TikTokVideo.py: ini.driver.execute_script("arguments[0].scrollIntoView(true);", ini.driver.find_element(By.CSS_SELECTOR,"[data-e2e='user-info']"))
                user_info = ini.page.locator("[data-e2e='user-info']").first
                if user_info.count() > 0:
                    user_info.evaluate("element => element.scrollIntoView(true)")
                else:
                    ini.page.evaluate("window.scrollTo(0, 0);")
            except Exception as e:
                pass
            
            ini.page.wait_for_timeout(1000)
            ini.error += 1
        
            # 滚动到底部以确保触底（如原始代码）
            try:
                 # TikTokVideo.py: ini.driver.execute_script("arguments[0].scrollIntoView(true);", ini.driver.find_element(By.CLASS_NAME, "user-page-footer"))
                 footer = ini.page.locator(".user-page-footer").first
                 if footer.count() > 0:
                     footer.evaluate("element => element.scrollIntoView(true)")
                 else:
                     ini.page.evaluate("window.scrollTo(0, document.body.scrollHeight);")
            except:
                pass
            ini.page.wait_for_timeout(5000) # 等待新请求进入

# 作品集下载
def DownloadAweme(ini, aweme_list):
    for aweme in aweme_list:
        ini.video_count += 1
        title = 'None'
        ini.fileSize = 0
        try:
            ini.authorName = ini.replace(aweme["author"]["nickname"])
            ini.descAll = aweme["desc"]
            ini.desc = ini.replace(aweme["desc"])[:ini.descLength]
            ini.id = aweme["aweme_id"]
            ini.createTime = time.strftime(ini.dateTimeFormat, time.localtime(aweme['create_time']))

            if ini.is_video(aweme):
                video_url = ""
                if ini.forceBestQuality and len(aweme['video']['bit_rate']):
                    videoBitRateList = aweme['video']['bit_rate']
                    maxHeight = max(videoBitRateList, key=lambda x: x['play_addr']['height'])['play_addr']['height']
                    videoList = [i for i in videoBitRateList if i['play_addr']['height'] == maxHeight]
                    maxBitRate = max(videoList, key=lambda x: x['bit_rate'])['bit_rate']
                    videoList = [i for i in videoList if i['bit_rate'] == maxBitRate]
                    
                    video_url = videoList[0]['play_addr']['url_list'][0]
                    ini.resolutionWidth = videoList[0]['play_addr']['width']
                    ini.resolutionHeight = videoList[0]['play_addr']['height']
                    ini.ratio = videoList[0]['gear_name']
                else:
                    video_url = aweme['video']['play_addr']['url_list'][0]
                    ini.resolutionWidth = aweme['video']['width']
                    ini.resolutionHeight = aweme['video']['height']
                    ini.ratio = aweme['video']['ratio']

                title = ini.replace(ini.videoName.replace('%authorName', ini.authorName).replace(
                    '%desc', ini.desc).replace('%id', ini.id).replace('%createTime', ini.createTime).replace(
                    '%resolutionWidth', str(ini.resolutionWidth)).replace(
                    '%resolutionHeight', str(ini.resolutionHeight)).replace('%ratio', str(ini.ratio)))
                
                if 1000 > DownloadVideo(ini, video_url, title) > 1:
                    raise Exception(f'{title}视频数据异常，文件小于1KB。')

                if ini.videoCoverDownload:
                    videoCoverURL = aweme['video']['cover']['url_list'][-1]
                    videoCoverTitle = title + '.jpeg'
                    DownloadImageOrMusic(ini, videoCoverURL, '', videoCoverTitle)
                
                if ini.videoMusicDownload:
                    if len(aweme['music']['play_url']["url_list"]):
                        videoMusicURL = aweme['music']['play_url']["url_list"][0]
                        videoMusicTitle = title + ini.replace(
                            '_' + aweme['music']['title'] + '_' + aweme['music']['author']) + '.mp3'
                        DownloadImageOrMusic(ini, videoMusicURL, '', videoMusicTitle)
                    else:
                        print(f"{title}视频音乐不可用")

                if ini.videoDescDownload:
                    if len(ini.desc):
                        if os.path.exists(f'{ini.path}/{title}.txt'):
                            print(f'{title}.txt 文件已经存在，跳过')
                        else:
                            with open(f'{ini.path}/{title}.txt', 'w', encoding='utf-8') as f:
                                f.write(ini.descAll)
            else:
                imageAlbumTitle = ini.replace(ini.imageAlbumName.replace('%authorName', ini.authorName).replace(
                    '%desc', ini.desc).replace('%id', ini.id).replace('%createTime', ini.createTime))
                
                print(f'正在下载：【{ini.video_count}】' + imageAlbumTitle + '图集')
                
                if not os.path.exists(ini.path + '/' + imageAlbumTitle):
                    os.makedirs(ini.path + '/' + imageAlbumTitle)
                
                images_list = aweme.get("images", [])
                for image in images_list:
                    image_url_list = [i for i in image["url_list"] if ".jpeg" in i]
                    if not image_url_list:
                         image_url_list = image["url_list"] # 回退方案
                    image_url = image_url_list[0]
                    
                    ini.resolutionWidth = image['width']
                    ini.resolutionHeight = image['height']
                    ini.basename = ini.replace(os.path.basename((urlparse(image_url)).path).split('.')[0])
                    
                    title = ini.imageName.replace('%authorName', ini.authorName).replace(
                        '%desc', ini.desc).replace('%id', ini.id).replace(
                        '%createTime', ini.createTime).replace('%resolutionWidth', str(ini.resolutionWidth)).replace(
                        '%resolutionHeight', str(ini.resolutionHeight)).replace('%basename', ini.basename) + ".jpeg"
                    
                    if 1000 > DownloadImageOrMusic(ini, image_url, imageAlbumTitle, title) > 1:
                        raise Exception(f'{title}图片数据异常，文件小于1KB。')
                
                if ini.imageMusicDownload:
                    if len(aweme['music']['play_url']["url_list"]):
                        imageMusicURL = aweme['music']['play_url']["url_list"][0]
                        imageMusicTitle = ini.replace(
                            aweme['music']['title'] + '_' + aweme['music']['author']) + '.mp3'
                        DownloadImageOrMusic(ini, imageMusicURL, imageAlbumTitle, imageMusicTitle)

                if ini.imageDescDownload:
                    if len(ini.desc):
                        if os.path.exists(f'{ini.path}/{imageAlbumTitle}/{imageAlbumTitle}.txt'):
                            print(f'{imageAlbumTitle}.txt 文件已经存在，跳过')
                        else:
                            with open(f'{ini.path}/{imageAlbumTitle}/{imageAlbumTitle}.txt', 'w', encoding='utf-8') as f:
                                f.write(ini.descAll)
            ini.success += 1
        except Exception as e:
            if ini.error < 6:
                ErrorLog(e)
                ini.error += 1
                print('下载失败，自动跳过: ' + title)
                continue
            else:
                raise Exception('异常太多，终止下载！')

# 视频下载
@retry(stop_max_attempt_number=3, wait_incrementing_start=5000, wait_incrementing_increment=10000)
def DownloadVideo(ini, video, title):
    fileSize = 0
    ini.downloaded = 0
    if os.path.exists(f'{ini.path}/{title}.mp4'):
        print(f'{title}.mp4 文件已经存在，跳过')
        ini.downloaded = 1
        return fileSize
    
    # 使用配置中的 headers，但确保它们是干净的
    # Requests headers 应该是一个字典。ini.header 是一个字典。
    response = requests.get(video, headers=ini.header, stream=True)
    
    # 获取文件大小
    total_size = int(response.headers.get('content-length', 0))
    
    # 使用 rich 进度条显示下载进度
    # 如果无法获取总大小，则使用不确定进度条
    if total_size > 0:
        with Progress(
            TextColumn("[bold blue]正在下载："),
            BarColumn(bar_width=40),
            DownloadColumn(),
            # "•",
            # TaskProgressColumn(),
            # "•",
            # TransferSpeedColumn(),
            # "•",
            # TimeElapsedColumn(),
            # "•",
            # TimeRemainingColumn(),
            TextColumn("[bold blue]{task.fields[filename]}"),
        ) as progress:
            task = progress.add_task("", total=total_size, filename=f"{title}.mp4")
            
            with open(f'{ini.path}/{title}.mp4', 'wb') as f:
                for chunk in response.iter_content(chunk_size=8192):
                    if chunk:
                        f.write(chunk)
                        progress.update(task, advance=len(chunk))
    else:
        # 当无法获取文件大小时，显示不确定进度条
        with Progress(
            TextColumn("[bold blue]正在下载："),
            BarColumn(bar_width=40),
            DownloadColumn(),
            # "•",
            # TaskProgressColumn(),
            # "•",
            # TransferSpeedColumn(),
            # "•",
            # TimeElapsedColumn(),
            # "•",
            # TimeRemainingColumn(),
            TextColumn("[bold blue]{task.fields[filename]}"),
        ) as progress:
            task = progress.add_task("", total=None, filename=f"{title}.mp4")
            
            with open(f'{ini.path}/{title}.mp4', 'wb') as f:
                for chunk in response.iter_content(chunk_size=8192):
                    if chunk:
                        f.write(chunk)
                        progress.update(task, advance=len(chunk))
    
    response.close()
    return total_size

# 图片和音乐下载
@retry(stop_max_attempt_number=3, wait_incrementing_start=5000, wait_incrementing_increment=10000)
def DownloadImageOrMusic(ini, image_url, imageAlbumTitle, title):
    fileSize = 0
    ini.downloaded = 0
    
    file_path = f'{ini.path}/{imageAlbumTitle}/{title}' if imageAlbumTitle else f'{ini.path}/{title}'
    
    if os.path.exists(file_path):
        print(f'{title} 文件已经存在，跳过')
        ini.downloaded = 1
        return fileSize
    
    # 获取文件大小
    response = requests.get(image_url, headers=ini.header, stream=True)
    total_size = int(response.headers.get('content-length', 0))
    
    # 使用 rich 进度条显示下载进度
    # 如果无法获取总大小，则使用不确定进度条
    if total_size > 0:
        with Progress(
            TextColumn("[bold blue]正在下载："),
            BarColumn(bar_width=40),
            DownloadColumn(),
            # "•",
            # TaskProgressColumn(),
            # "•",
            # TransferSpeedColumn(),
            # "•",
            # TimeElapsedColumn(),
            # "•",
            # TimeRemainingColumn(),
            TextColumn("[bold blue]{task.fields[filename]}"),
        ) as progress:
            task = progress.add_task("", total=total_size, filename=title)
            
            with open(file_path, 'wb') as f:
                for chunk in response.iter_content(chunk_size=8192):
                    if chunk:
                        f.write(chunk)
                        progress.update(task, advance=len(chunk))
    else:
        # 当无法获取文件大小时，显示不确定进度条
        with Progress(
            TextColumn("[bold blue]正在下载："),
            BarColumn(bar_width=40),
            DownloadColumn(),
            # "•",
            # TaskProgressColumn(),
            # "•",
            # TransferSpeedColumn(),
            # "•",
            # TimeElapsedColumn(),
            # "•",
            # TimeRemainingColumn(),
            TextColumn("[bold blue]{task.fields[filename]}"),
        ) as progress:
            task = progress.add_task("", total=None, filename=title)
            
            with open(file_path, 'wb') as f:
                for chunk in response.iter_content(chunk_size=8192):
                    if chunk:
                        f.write(chunk)
                        progress.update(task, advance=len(chunk))
    
    response.close()
    return total_size

# 格式化文件大小显示
def format_file_size(size):
    if size is None:
        return "???"
    for unit in ['B', 'KB', 'MB', 'GB']:
        if size < 1024.0:
            return f"{size:.1f}{unit}"
        size /= 1024.0
    return f"{size:.1f}TB"

# 格式化文件大小用于进度条显示
def format_progress_size(completed, total):
    completed_str = format_file_size(completed)
    total_str = format_file_size(total) if total else "???"
    return f"{completed_str}/{total_str}"

# 写入日志
def ErrorLog(error):
    if not os.path.exists('video/Log'):
        os.makedirs('video/Log')
    log_name = time.strftime('%Y-%m-%d', time.localtime(time.time()))
    date = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(time.time()))
    errorContent = f'====================={date}=====================\n{error}\n=============================================================\n'
    with open(f'video/Log/{log_name}.log', 'a', encoding='utf-8') as f:
        f.write(errorContent)
    return log_name

# 主页下载
def ReadUrl(prompt):
    """
    读取用户输入并自动从分享文案中提取网址。

    用户直接粘贴的往往是整段分享文案，例如
    "长按复制此条消息，打开抖音搜索，查看TA的更多作品。 https://v.douyin.com/Arg0O9617Rg/"
    这里只取其中的网址，并提示识别到的类型。
    """
    links = parse_share_text(input(prompt))
    if not links:
        raise NoneDataError('未从输入中识别到链接，请检查后重试')
    link = links[0]
    print(f'已识别链接：{link.url}（{link.label}）')
    if len(links) > 1:
        print(f'提示：输入中共有 {len(links)} 个链接，默认取第一个')
    return link.url


def Home(ini, *url):
    ini.url = url[0] if len(url) else ReadUrl('请输入主页链接（可直接粘贴整段分享文案）：')
    
    print('*****************  请配合开展人机验证，然后等待数据读取及处理  *********************')
    InitBrowser(ini)
    ini.page.goto(ini.url)
    
    try:
        ini.page.wait_for_function("document.title.includes('抖音')", timeout=30000)
    except:
        print('*****************  超过30秒未识别到页面关键字，加载异常  *********************')
    time.sleep(5)
    
    GetCookies(ini)
    
    data = GetFrontPageUserData(ini)
    if data is None:
        print('*****************  数据加载异常，跳过  *********************')
        ini.end()
        return

    try:
        ini.authorName = ini.replace(data["user"]["user"]["nickname"])
    except KeyError:
         # 结构可能不同
         print("警告: 无法从数据中解析用户昵称。")
         ini.authorName = "Unknown"

    ini.path = f'video/主页/{ini.authorName}'
    if not os.path.exists(ini.path):
        os.makedirs(ini.path)
    
    print('*****************  开始下载首页视频，采集过程中浏览器不能最小化，可以不置顶  *********************')
    
    if ini.userAvatarDownload:
        try:
            userAvatarURL = 'https:' + data["user"]["user"]["avatar300Url"]
            userAvatarTitle = ini.authorName + os.path.splitext((userAvatarURL.split('?')[0]))[-1]
            DownloadImageOrMusic(ini, userAvatarURL, '', userAvatarTitle)
        except:
            pass

    DownloadByURL(ini, '/aweme/v1/web/aweme/post/')

# 喜欢下载
def Like(ini, *url):
    ini.url = url[0] if len(url) else ReadUrl('请输入用户主页链接（可直接粘贴整段分享文案）：')

    print('*****************  请配合开展人机验证，然后等待数据读取及处理  *********************')
    InitBrowser(ini)
    ini.page.goto(ini.url)

    try:
        ini.page.wait_for_function("document.title.includes('抖音')", timeout=30000)
    except:
        print('*****************  超过30秒未识别到页面关键字  *********************')
    time.sleep(5)
    
    GetCookies(ini)
    
    data = GetFrontPageUserData(ini)
    if data is None:
        print('*****************  数据加载异常，跳过  *********************')
        ini.end()
        return

    # 获取用户名称
    try:
        ini.authorName = ini.replace(data["user"]["user"]["nickname"])
    except KeyError:
        # 结构可能不同
        print("警告: 无法从数据中解析用户昵称。")
        ini.authorName = "Unknown"

    ini.path = f'video/喜欢/{ini.authorName}'
    if not os.path.exists(ini.path):
        os.makedirs(ini.path)
    
    print('*****************  跳转喜欢页面  *********************')
    # 使用 goto 带有查询参数或点击逻辑
    # 原始使用 get(current_url + '?showTab=like')；
    # 若 URL 已带查询参数，直接拼 '?' 会变成 ...?a=1?showTab=like，这里改为正确拼接
    ini.page.goto(with_query_param(ini.page.url, showTab='like'))
    time.sleep(5)
    
    DownloadByURL(ini, '/aweme/v1/web/aweme/favorite/')

# 合集下载
def Collection(ini, *url):
    ini.url = url[0] if len(url) else ReadUrl('请输入视频合集链接（可直接粘贴整段分享文案）：')
    
    InitBrowser(ini)
    ini.page.goto(ini.url)
    try:
        ini.page.wait_for_function("document.title.includes('抖音')", timeout=30000)
    except:
        pass
    time.sleep(5)
    
    GetCookies(ini)
    data = GetFrontPageUserData(ini)
    
    # 提取 mix_id 和 info 的逻辑
    # data["aweme"]['detail']["mixInfo"]...
    try:
        ini.authorName = ini.replace(data["aweme"]['detail']["authorInfo"]["nickname"])
        mix_id = data["aweme"]['detail']["mixInfo"]["mixId"]
        collection_name = ini.replace(data["aweme"]['detail']["mixInfo"]["mixName"])
    except:
        print("解析合集信息失败。")
        ini.end()
        return

    ini.path = f'video/合集/{ini.authorName}/{collection_name}'
    if not os.path.exists(f'video/合集/{ini.replace(ini.authorName)}'):
        os.makedirs(f'video/合集/{ini.replace(ini.authorName)}')
    if not os.path.exists(ini.path):
        os.makedirs(ini.path)
        
    print('*****************   开始下载作品  *********************')
    
    while True:
        url = f'https://www.douyin.com/web/api/mix/item/list/?reflow_source=reflow_page&mix_id={mix_id}&count=10&cursor={ini.max_cursor}'
        try:
            resp = requests.get(url, headers=ini.header)
            data = resp.json()
            
            aweme_list = data.get('aweme_list', [])
            DownloadAweme(ini, aweme_list)
            
            if ini.quickDownload and ini.downloaded:
                print('*****************  已下载完最近更新视频，后续内容跳过  *********************')
                ini.end()
                return

            if data.get('has_more'):
                ini.max_cursor = data.get('cursor')
            else:
                ini.end()
                return
        except Exception as e:
            print(f"合集下载错误: {e}")
            break

# 收藏下载
def Favorite(ini):
    ini.url = 'https://www.douyin.com/user/self'
    
    InitBrowser(ini)
    ini.page.goto(ini.url)
    try:
        ini.page.wait_for_function("document.title.includes('抖音')", timeout=30000)
    except:
        pass
    
    GetCookies(ini)
    data = GetFrontPageUserData(ini)
    
    try:
        ini.authorName = ini.replace(data["user"]["user"]["nickname"])
    except:
        ini.authorName = "MyFavorite"

    ini.page.goto('https://www.douyin.com/user/self?showTab=favorite_collection')
    time.sleep(5)
    
    ini.path = f'video/收藏/{ini.authorName}'
    if not os.path.exists(ini.path):
        os.makedirs(ini.path)
        
    DownloadByURL(ini, '/aweme/v1/web/aweme/listcollection/')

# 批量下载
def MultipleDownload(ini):
    """批量下载：清单来自 SQLite，数据库为空时回退旧的 DownloadList.txt。"""
    db = getattr(ini, '_db', None) or get_db()

    items = db.get_download_list()
    if not items:
        items = LoadLegacyTxtList()
    if not items:
        print('下载列表为空，请先向 config/config.db 的 download_list 表添加条目')
        return

    print(f'*****************  读取下载清单，共 {len(items)} 条  *****************')

    labels = {'home': '主页作品', 'like': '喜欢', 'collection': '合集'}

    for item in items:
        url = item['url']
        list_type = item.get('list_type', 'home')
        if list_type not in labels:
            continue
        print(f"*****************  正在下载 {url} 的{labels[list_type]}  *****************")
        try:
            if list_type == 'collection':
                Collection(ini, url)
            else:
                handler = Home if list_type == 'home' else Like
                try:
                    handler(ini, url)
                except NoneDataError:
                    ini.noneDataError += 1
                    handler(ini, url)
            # 成功则清掉上次记录的错误
            db.clear_download_error(url)
        except NoneDataError:
            print('数据加载异常，重试2次失败，跳过该地址的下载')
        except Exception as e:
            print(f'下载 {url} 时出错：{e}')
        finally:
            if ini.noneDataError:
                ini.noneDataError = 0
            ini.get_config()

    print('*****************  下载完成  *****************')


def LoadLegacyTxtList():
    """兼容旧的 DownloadList.txt，返回与数据库一致的结构（仅在库为空时使用）。"""
    items = []
    txt = 'DownloadList.txt'
    if not os.path.exists(txt):
        return items
    print('警告: 使用旧的 DownloadList.txt，建议迁移到数据库')
    mapping = {'主页': 'home', '喜欢': 'like', '合集': 'collection'}
    with open(txt, 'r', encoding='utf-8') as f:
        lines = f.readlines()
    for line in lines:
        try:
            if line.startswith('#') or line.isspace():
                continue
            parts = line.split(' ', 1)
            if len(parts) < 2:
                continue
            links = parse_share_text(parts[1])
            if not links:
                continue
            items.append({
                'id': None,
                'list_type': mapping.get(parts[0].strip(), 'home'),
                'url': links[0].url,
                'remark': parts[0].strip(),
                'last_error': None,
            })
        except Exception:
            continue
    return items


def Start():
    try:
        ini = VideoInit()
        while True:
            print('=====================================================')
            print('*********** 抖音作品爬虫工具 (Playwright Version) ***************')
            print('=====================================================')
            print('1.下载用户主页作品(可用)\t\t2.下载用户喜欢作品(可用)\n3.下载用户作品合集(可用)\t\t4.下载自己收藏作品(可用)\n5.批量下载用户作品(可用)\t\t6.退出程序')
            print('=====================================================')
            choice = input('请输入序号选择类型：')
            
            if choice == '1':
                try:
                    if ini.noneDataError < 2:
                        Home(ini)
                    else:
                        raise NoneDataError('数据加载异常')
                except NoneDataError:
                    ini.noneDataError += 1
                    Home(ini, ini.url)
                ini.noneDataError = 0
            elif choice == '2':
                try:
                    if ini.noneDataError < 2:
                        Like(ini)
                    else:
                        raise NoneDataError('数据加载异常')
                except NoneDataError:
                    ini.noneDataError += 1
                    Like(ini, ini.url)
                ini.noneDataError = 0
            elif choice == '3':
                Collection(ini)
            elif choice == '4':
                try:
                    if ini.noneDataError < 2:
                        Favorite(ini)
                    else:
                        raise NoneDataError('数据加载异常')
                except NoneDataError:
                    ini.noneDataError += 1
                    Favorite(ini)
                ini.noneDataError = 0
            elif choice == '5':
                MultipleDownload(ini)
            elif choice == '6':
                ini.close()
                sys.exit()
            else:
                print('输入错误，请重新输入！')
    except Exception as e:
        log_name = ErrorLog(e)
        print(f'程序出现错误，错误日志已保存至 video/Log/{log_name}.log')
        try:
            if 'ini' in locals():
                ini.close()
        except:
            pass

if __name__ == '__main__':
    Start()
