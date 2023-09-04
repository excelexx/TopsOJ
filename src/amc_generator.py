import os
import numpy

cnt = 0
for root, dirs, files in os.walk("/root/TopsOJ/src/static/AMC"):
    for filename in files:
        print(os.path.join(root, filename))
        cnt += 1
print("E")
