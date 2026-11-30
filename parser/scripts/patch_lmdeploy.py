"""Windows에서 lmdeploy PyTorch 엔진이 죽는 버그를 고친다(여러 번 실행해도 안전).

np.random.randint(0xffffffff)는 Windows의 기본 정수(int32) 범위를 넘어 ValueError를 낸다.
사용: .envs/mineru/Scripts/python scripts/patch_lmdeploy.py
"""
import importlib.util
from pathlib import Path

spec = importlib.util.find_spec("lmdeploy")
if spec is None:
    raise SystemExit("lmdeploy가 이 가상환경에 없다")
path = Path(spec.origin).parent / "pytorch" / "strategies" / "ar" / "sampling.py"
src = path.read_text(encoding="utf-8")
old, new = "np.random.randint(0xffffffff)]", "np.random.randint(0xffffffff, dtype=np.int64)]"
if new in src:
    print("이미 고쳐져 있다:", path)
elif old in src:
    path.write_text(src.replace(old, new), encoding="utf-8")
    print("고쳤다:", path)
else:
    print("고칠 곳을 찾지 못했다(lmdeploy 버전이 바뀌었을 수 있다):", path)
