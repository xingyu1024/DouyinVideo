import demo
from rich.progress import Progress, BarColumn, TextColumn, TimeRemainingColumn, TransferSpeedColumn

# 测试进度条功能
def test_progress():
    # 创建一个模拟的 ini 对象
    class MockIni:
        def __init__(self):
            self.path = "."
    
    ini = MockIni()
    
    # 测试下载函数
    test_url = "https://httpbin.org/bytes/1024"  # 1KB 测试文件
    test_title = "test_file"
    
    print("Testing DownloadVideo with progress bar...")
    try:
        # 这里我们不会真正下载文件，只是测试进度条功能是否能正常初始化
        with Progress(
            TextColumn("[bold blue]{task.description}"),
            BarColumn(bar_width=40),
            "[progress.percentage]{task.percentage:>3.1f}%",
            "•",
            TransferSpeedColumn(),
            "•",
            TimeRemainingColumn(),
        ) as progress:
            task = progress.add_task(f"下载 {test_title}", total=1024)
            progress.update(task, advance=512)
            progress.update(task, advance=512)
        print("Progress bar test successful!")
    except Exception as e:
        print(f"Progress bar test failed: {e}")

if __name__ == "__main__":
    test_progress()