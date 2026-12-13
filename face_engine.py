"""OpenCV reference encoding, compatible with the existing local SFace index."""

import threading

import cv2
import numpy as np
from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

register_heif_opener(thumbnails=False)
cv2.setNumThreads(1)
local = threading.local()


def analyze(p, models):
    if not hasattr(local,'detector'):
        local.detector=cv2.FaceDetectorYN.create(str(models/'yunet.onnx'),'',(320,320),.83,.3,200)
        local.recognizer=cv2.FaceRecognizerSF.create(str(models/'sface.onnx'),'')
    with Image.open(p) as img:
        if img.format=='JPEG':img.draft('RGB',(1280,1280))
        img=ImageOps.exif_transpose(img)
        img.thumbnail((1280,1280),Image.Resampling.LANCZOS)
        if min(img.size)<24:return []
        frame=cv2.cvtColor(np.asarray(img.convert('RGB')),cv2.COLOR_RGB2BGR)
    h,w=frame.shape[:2]
    local.detector.setInputSize((w,h))
    _,faces=local.detector.detect(frame)
    result=[]
    if faces is not None:
        for face in faces:
            if min(face[2:4])<24:continue
            aligned=local.recognizer.alignCrop(frame,face)
            vec=local.recognizer.feature(aligned).reshape(-1).astype('<f4')
            mag=np.linalg.norm(vec)
            if mag>0:
                result.append((float(face[0]/w),float(face[1]/h),float(face[2]/w),float(face[3]/h),float(face[-1]),vec/mag))
    return result
