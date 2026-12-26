"""Synthetic transcript tampering tests only. No game or simulation imports."""
from collections import Counter
from copy import deepcopy
from hashlib import sha256
import json
from unittest import TestCase

from tests.stage310_address import _address, _boundary, _impacts, _tape


ORIGINAL="0123456789abcdef"
LABEL="abcd1234abcd1234"
SPEC=dict(own="me",enemy="other",seed=ORIGINAL,battle="battle")


def query(module,suffix,seed,index):
    address=seed+suffix
    return [module,ORIGINAL+suffix,address,sha256(address.encode()).hexdigest(),index]


class AddressProof(TestCase):
    def setUp(self):
        prefix=query("parry_runtime","|me|9|parry",ORIGINAL,0)
        hit=query("damage_resolution","|battle|29|me|other|basic|basic||hit",LABEL,1)
        self.data=dict(mode="sample",label=LABEL,prefix_count=1,observers={},boundary={},
                       queries=[prefix,hit,prefix.copy(),hit.copy()])

    def test_repeated_and_committed_timing(self):
        counts=Counter()
        _tape(SPEC,self.data,counts)
        self.assertEqual((counts["repeats"],counts["frozen_reuse"],counts["fresh"]),(2,1,1))
        self.data["queries"][2]=query("parry_runtime","|me|9|parry",LABEL,2)
        with self.assertRaises(AssertionError):_tape(SPEC,self.data,Counter())

    def test_no_cursor_or_rehashed_prefix(self):
        for field,bad in (("prefix_count",0),("prefix_count",2),("label",ORIGINAL),("mode","identity")):
            with self.assertRaises(AssertionError):
                _tape(SPEC,dict(self.data,**{field:bad}),Counter())
        for col,bad in ((0,"guard_runtime"),(1,"forged|address"),(2,"forged"),(3,"0"*64),(4,0)):
            corrupt=deepcopy(self.data)
            corrupt["queries"][1][col]=bad
            with self.assertRaises(AssertionError):_tape(SPEC,corrupt,Counter())

    def test_whole_namespace_not_a_changed_target_or_uuid(self):
        keys=[query("attack_variant_runtime","|battle|20|me|other|12|jab",ORIGINAL,0),
              query("movement_runtime","|battle|31|me|jitter_angle",LABEL,1),
              query("search_runtime","|battle|31|me|2|0|anchor:bridge:angle:3",LABEL,2)]
        counts=Counter()
        _tape(SPEC,dict(self.data,queries=keys),counts)
        self.assertEqual(counts["domain_search"],1)
        keys[1]=query("movement_runtime","|other_uuid|31|me|jitter_angle",LABEL,1)
        with self.assertRaises(AssertionError):_tape(SPEC,dict(self.data,queries=keys),Counter())

    def test_anatomy_domain_preserves_ordinal(self):
        parts=["anatomical_side_v1",ORIGINAL,"battle",39,"me","other",7,"cross","ARMS"]
        native=json.dumps(parts,separators=(",",":"))
        category,stored=_address("anatomy_policy",native,ORIGINAL,"battle",{"me","other"},LABEL)
        self.assertEqual(category,"side")
        self.assertEqual(json.loads(stored),[parts[0],LABEL,*parts[2:]])

    def test_hit_receipt_requires_actual_address_and_value(self):
        keys=_tape(SPEC,self.data,Counter())
        hit=self.data["queries"][1]
        roll=round(int(hit[3][:16],16)/2**64,12)
        attack=[0,28,29,"me","other","jab",29,"MISS",0,hit[3],roll,None,0,1,6,"ordinary",.6,None]
        trace=dict(attacks=[attack],raw_events=[{},dict(payload=dict(hit_roll=roll,hit_chance=.6))],zones=[])
        counts=Counter()
        _impacts(SPEC,trace,keys,counts)
        self.assertEqual(counts["hit_keys"],1)
        attack[10]+=0.01
        with self.assertRaises(AssertionError):_impacts(SPEC,trace,keys,Counter())

    def test_pending_link_is_the_committed_start(self):
        w=dict(own="me",target="other",tick=28,native="jab",prefix_length=23,state="s",rng="r",sta=77)
        actors={"me":dict(stamina=77,pending=None),"other":dict(attack_start_seq=9,attack_active_tick=29,
            attack_recovery_until_tick=31,pending=dict(target_id="me",attack_variant="cross",recovery_until_tick=31))}
        at=dict(w,actors=actors,order=list(actors),seed=ORIGINAL,battle="battle")
        b=dict(focal=w,order=list(actors),rng=dict(initial="r",terminal="r"),random=dict(self.data,boundary=at),
               attacks=[[9,27,29,"other","me","cross",29,"MISS",0,None,None,None,0,24]])
        counts=Counter()
        keys=_tape(SPEC,b["random"],counts)
        _boundary(SPEC,b,keys,counts)
        self.assertEqual(counts["pending_prior_addresses"],1)
        actors["other"]["attack_start_seq"]=8
        with self.assertRaises(AssertionError):_boundary(SPEC,b,keys,Counter())
