"""Exact sources and explicit handoffs; no implicit decimalization of floats."""
from fractions import Fraction as F
from math import isqrt
from app.services.combat_v2.precision_numeric import PrecisionError, bounded, source_number, public_integer, SAFE_INTEGER
from app.services.combat_v2.rational_registry import PROFILE, coefficient as C

def active(value):
    snapshot = getattr(value, 'snapshot', value)
    return (getattr(snapshot, 'hero_stat_contract', None) or {}).get('profile') == PROFILE or getattr(value,'combat_profile',None)==PROFILE

def source(value, stage='source'):
    # Fractions are internal computed values only; external snapshots use strict source_number.
    return bounded(value,stage) if type(value) is F else source_number(value,stage)[0]

def provenance(value, stage):
    exact, record=source_number(value,stage)
    record['kind']={'integer':'EXACT_INTEGER','stored_binary64':'STORED_BINARY64','exact_decimal':'EXACT_DECIMAL_SOURCE'}[record['kind']]
    return record

def quantize(value, digits=6):
    return F(round(bounded(source(value)*10**digits,'quantize')),10**digits)

def decoded(value, digits=6, stage='quantized'):
    """Admit only the canonical binary64 encoding of a declared fixed-point field."""
    exact=source(value,stage)
    result=quantize(exact,digits)
    if float(result)!=value:
        raise PrecisionError('UNQUALIFIED_QUANTIZED_SOURCE',stage)
    return result

def public(value, digits=6):
    result=quantize(value,digits)
    if abs(result)>SAFE_INTEGER:
        raise PrecisionError('UNSAFE_SERIALIZATION','rational.public')
    return float(result)

def clamp(value, low, high):
    return max(source(low),min(source(high),source(value)))

def rounded_integer(value, stage, mode='round', minimum=None):
    value=bounded(source(value),stage)
    result=value.numerator//value.denominator if mode=='floor' else round(value)
    return public_integer(max(minimum,result) if minimum is not None else result,stage)

def sqrt_product_quantized(square, factor=1, digits=6):
    """Certified irrational handoff: refine rational enclosing sqrt until both round alike.

    No rounding of the sqrt intermediate; multiplication occurs on both bounds.
    Perfect rational squares are handled exactly (including midpoint ties).
    """
    x,k=source(square),source(factor)
    if x<0 or k<0:raise PrecisionError('INVALID_PHYSICAL_INPUT','sqrt_product')
    n,d=isqrt(x.numerator),isqrt(x.denominator)
    if n*n==x.numerator and d*d==x.denominator:return quantize(F(n,d)*k,digits)
    for bits in (64,128,256,512,1024):
        scale=1<<bits
        lo=F(isqrt((x.numerator*scale*scale)//x.denominator),scale)
        a,b=quantize(lo*k,digits),quantize((lo+F(1,scale))*k,digits)
        if a==b:return a
    raise PrecisionError('UNREPRESENTABLE_INTERMEDIATE','sqrt_quantization_boundary')
