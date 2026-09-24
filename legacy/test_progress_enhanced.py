#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
增强版测试脚本用于验证demo.py中的进度条功能
"""

import sys
import os

# 添加项目根目录到Python路径
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from demo import VideoInit, DownloadVideo, DownloadImageOrMusic
import requests
import tempfile
import shutil

def test_progress_bars():
    """测试进度条显示功能"""
    print("开始测试进度条显示功能...")
    
    # 创建临时目录用于测试
    test_dir = os.path.join(tempfile.gettempdir(), 'douyin_test')
    if not os.path.exists(test_dir):
        os.makedirs(test_dir)
    
    try:
        # 初始化
        ini = VideoInit()
        ini.path = test_dir
        
        # 测试一个小文件的下载（使用httpbin.org提供的测试文件）
        print("\n1. 测试视频下载进度条...")
        test_video_url = "https://httpbin.org/bytes/102400"  # 100KB测试文件
        DownloadVideo(ini, test_video_url, "test_video")
        
        print("\n2. 测试图片下载进度条...")
        test_image_url = "https://httpbin.org/bytes/51200"  # 50KB测试文件
        DownloadImageOrMusic(ini, test_image_url, "", "test_image.jpg")
        
        print("\n3. 测试已存在文件的情况...")
        # 再次下载同名文件，测试跳过情况
        DownloadVideo(ini, test_video_url, "test_video.mp4")
        
        print("\n4. 测试未知大小文件的情况...")
        # 使用一个可能不返回content-length的URL
        test_unknown_url = "https://httpbin.org/stream-bytes/76800"  # 75KB流式文件
        DownloadImageOrMusic(ini, test_unknown_url, "", "test_unknown_size.jpg")
        
        print("\n所有测试完成!")
        
    except Exception as e:
        print(f"测试过程中发生错误: {e}")
        import traceback
        traceback.print_exc()
    finally:
        # 清理测试文件
        try:
            shutil.rmtree(test_dir)
            print(f"\n已清理测试目录: {test_dir}")
        except:
            pass

if __name__ == "__main__":
    test_progress_bars()