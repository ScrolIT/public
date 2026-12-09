import torch

print("CUDA 사용 가능 여부:", torch.cuda.is_available())
print("사용 가능한 GPU 개수:", torch.cuda.device_count())
if torch.cuda.is_available():
  print("디바이스 이름:", torch.cuda.get_device_name(0))


import time

while True:
    print("실행 중...")
    time.sleep(1)  # 1초 대기