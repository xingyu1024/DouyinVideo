#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
测试脚本用于调试demo.py中的进度条问题
"""

import sys
import os

# 添加项目根目录到Python路径
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from demo import VideoInit, Like
import traceback

def test_like_download():
    """测试喜欢作品下载功能"""
    print("开始测试喜欢作品下载功能...")
    
    try:
        # 初始化
        ini = VideoInit()
        
        # 从DownloadList.txt读取喜欢的URL
        url = None
        if os.path.exists('DownloadList.txt'):
            with open('DownloadList.txt', 'r', encoding='utf-8') as f:
                for line in f.readlines():
                    if not line.startswith('#') and not line.isspace():
                        parts = line.strip().split(' ', 1)
                        if len(parts) >= 2 and parts[0] == '喜欢':
                            import re
                            urls = re.findall(r"https?://[\S]+/[\S]*", parts[1])
                            if urls:
                                url = urls[0]
                                break
        
        if url:
            print(f"使用URL: {url}")
            Like(ini, url)
        else:
            print("未在DownloadList.txt中找到喜欢类型的URL")
            # 让用户手动输入
            Like(ini)
            
    except Exception as e:
        print(f"测试过程中发生错误: {e}")
        traceback.print_exc()
    finally:
        try:
            ini.close()
        except:
            pass

if __name__ == "__main__":
    test_like_download()