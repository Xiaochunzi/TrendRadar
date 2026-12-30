"""Compatibility entry for the Sanlian trial, using the shared summary engine."""
import importlib.util
from pathlib import Path
spec=importlib.util.spec_from_file_location('magazine_shared_summary',Path(__file__).with_name('summary_engine.py'))
engine=importlib.util.module_from_spec(spec);spec.loader.exec_module(engine)

def summarize(original,title,issue,ai=None,binary=None,cache_dir=None):
    if not 1200<=len(original)<=22000:raise ValueError('三联全文长度不符合总结条件，未截断处理')
    return engine.summarize(original,title,issue,ai,binary,cache_dir,length=6000,min_source=1200,min_output=600,max_output=10000)
