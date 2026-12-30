"""Isolated file/PCM-only native Nemotron ASR adapter. No device, network or provider."""
from __future__ import annotations
import ctypes as C, hashlib, os, time, zipfile
from pathlib import Path
import numpy as np

LAB=Path(__file__).resolve().parent.parent
BIN=LAB/'runtime'/'nemo-speech-0.4.0-windows-x86_64-cpu'/'bin'
MODEL=LAB/'nemotron-speech-streaming-en-0.6b.q8_0.gguf'
ZIP=LAB/'nemo-speech-0.4.0-windows-x86_64-cpu.zip'
ZIP_SHA='4b63d229e79ac286db87f9363e319eba04054011c8b6b03db7efbfcaf2634918'
MODEL_SHA='d9a01898d2a611c8764e23a1c2f45e70bbd5a425dc4de93692ac951dd603812d'
P=C.c_void_p
class Backend(C.Structure):
    _fields_=[('size',C.c_size_t),('gpu',C.c_int32)]
class Model(C.Structure):
    _fields_=[('size',C.c_size_t),('path',C.c_char_p),('name',C.c_char_p)]
class Streaming(C.Structure):
    _fields_=[('size',C.c_size_t),('chunk_size',C.c_float),('ctc_left_padding',C.c_float),('ctc_right_padding',C.c_float),('rnnt_right_context',C.c_int32)]
class Endpoint(C.Structure):
    _fields_=[('size',C.c_size_t),('enable',C.c_bool),('vad_based',C.c_bool),('stop_history_eou_ms',C.c_int32)]
class Config(C.Structure):
    _fields_=[('size',C.c_size_t)]+[(s,P) for s in ('backend','model','streaming','decoder','vad','endpointing','postproc','diar','batching','salm')]
class Options(C.Structure):
    _fields_=[('size',C.c_size_t),('request_id',C.c_char_p),('language_code',C.c_char_p),('interim_results',C.c_bool),('enable_word_time_offsets',C.c_bool),('enable_automatic_punctuation',C.c_bool),('verbatim_transcripts',C.c_bool),('profanity_filter',C.c_bool),('stop_history_eou_ms',C.c_int32),('speech_contexts',P),('speech_context_count',C.c_size_t),('max_alternatives',C.c_int32),('enable_speaker_diarization',C.c_bool),('max_speaker_count',C.c_int32),('target_language',C.c_char_p)]
def digest(path):
    with path.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def verify():
    if digest(ZIP)!=ZIP_SHA or digest(MODEL)!=MODEL_SHA: raise RuntimeError('Pinned ASR assets differ')
    with zipfile.ZipFile(ZIP) as z:
        members={Path(i.filename).name:i for i in z.infolist() if not i.is_dir() and Path(i.filename).parent.name=='bin'}
        if set(members)!={x.name for x in BIN.iterdir() if x.is_file()}: raise RuntimeError('Unexpected runtime binary inventory')
        for name,i in members.items():
            with z.open(i) as f: expected=hashlib.sha256(f.read()).hexdigest()
            if digest(BIN/name)!=expected: raise RuntimeError('Runtime binary differs')
class NativeASR:
    def __init__(self):
        verify(); self.dll_dir=os.add_dll_directory(str(BIN)); self.dll=C.CDLL(str(BIN/'nemo_speech_asr_c-3.dll')); self.handle=P()
        bindings={'create':(C.c_int,[C.POINTER(Config),C.POINTER(P)]),'destroy':(None,[P]),'recognition_options_default':(Options,[]),'streaming_recognize':(C.c_int,[P,C.POINTER(Options),C.POINTER(P)]),'stream_push_f32':(C.c_int,[P,C.POINTER(C.c_float),C.c_size_t,C.c_int32]),'stream_next':(C.c_int,[P,C.POINTER(P)]),'stream_finish':(C.c_int,[P]),'stream_close':(None,[P]),'result_is_final':(C.c_bool,[P]),'result_transcript':(C.c_char_p,[P,C.c_size_t]),'result_alternative_count':(C.c_size_t,[P]),'result_destroy':(None,[P]),'last_error':(C.c_char_p,[])}
        for name,(result,args) in bindings.items():
            fn=getattr(self.dll,'nemo_speech_asr_'+name);fn.restype=result;fn.argtypes=args;setattr(self,name,fn)
        b=Backend(C.sizeof(Backend),-1);m=Model(C.sizeof(Model),os.fsencode(MODEL),None);s=Streaming(C.sizeof(Streaming),0.16,0.,0.,1);e=Endpoint(C.sizeof(Endpoint),False,False,0)
        cfg=Config(C.sizeof(Config));cfg.backend=C.addressof(b);cfg.model=C.addressof(m);cfg.streaming=C.addressof(s);cfg.endpointing=C.addressof(e)
        try: self.check(self.create(C.byref(cfg),C.byref(self.handle)))
        except Exception: self.close();raise
    def check(self,status):
        if status: raise RuntimeError(f'Native ASR status {status}: '+(self.last_error() or b'').decode('utf-8','replace')[:300])
    def close(self):
        if self.handle: self.destroy(self.handle); self.handle=P()
        if self.dll_dir: self.dll_dir.close(); self.dll_dir=None
    def transcribe(self,a,cancel):
        if not self.handle: raise RuntimeError('Recognizer closed')
        opts=self.recognition_options_default(); opts.interim_results=True;opts.enable_automatic_punctuation=False
        stream=P(); self.check(self.streaming_recognize(self.handle,C.byref(opts),C.byref(stream)))
        finals=[];part=None;chunks=[];count=0
        def drain():
            nonlocal part,count
            while True:
                if cancel.is_set(): raise InterruptedError('Cancelled')
                result=P();self.check(self.stream_next(stream,C.byref(result)))
                if not result: return
                try:
                    if self.result_alternative_count(result):
                        text=(self.result_transcript(result,0) or b'').decode('utf-8');count+=1
                        if self.result_is_final(result): finals.append(text)
                        else:part=text
                finally:self.result_destroy(result)
        try:
            data=np.ascontiguousarray(a,dtype=np.float32)
            if data.ndim!=1: raise ValueError('Mono PCM only')
            for i in range(0,len(data),2560):
                if cancel.is_set():raise InterruptedError('Cancelled')
                chunk=data[i:i+2560];start=time.perf_counter();self.check(self.stream_push_f32(stream,chunk.ctypes.data_as(C.POINTER(C.c_float)),len(chunk),16000));drain();chunks.append(time.perf_counter()-start)
            self.check(self.stream_finish(stream));drain()
            if not finals: raise RuntimeError('Missing ASR final')
            return ' '.join(x for x in finals if x).strip(),{'chunks':len(chunks),'mean_chunk_ms':1000*sum(chunks)/max(1,len(chunks)),'results':count}
        finally:self.stream_close(stream)


