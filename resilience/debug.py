import os
import subprocess

if __name__ == "__main__":
    subprocess.run(["make", "build/libresilience.a"], check=True)
    subprocess.run([os.getenv("CXX", "c++"), "-O2", "debug.cpp",
                    "build/libresilience.a", "-o", "build/debug_exec"], check=True)
    subprocess.run(["build/debug_exec"], check=True)
