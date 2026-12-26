"""Observer and information-flow fixtures only. No battle or training examples."""
from unittest import TestCase
from unittest.mock import Mock, patch
from math import nextafter

from tests import stage39_kernel as k
from tests import test_stage37_kernel as prior


def resolved(seq=3,tick=24,own="a",target="b",outcome="hit",**fields):
    r=dict(seq=seq,actor=own,target=target,tick=tick,result_seq=seq+1,
           type="ordinary",outcome=outcome,visible=True,available_tick=tick,visible_tick=tick)
    r.update(fields)
    return r


class FeedbackTests(TestCase):
    def power(self,row,tick=24,edge=8):
        return k.feedback(row,"a","b",tick,edge)

    def test_completed_and_visible_zero_is_not_missing_feedback(self):
        for result in k.ZERO:
            self.assertEqual(self.power(resolved(outcome=result)),(False,"known"))
        for result in k.POSITIVE:
            self.assertEqual(self.power(resolved(outcome=result)),(True,"known"))
        for reason,row in (("absent",None),("unseen",resolved(visible=False)),
                           ("counter",resolved(type="counter")),("ambiguous",resolved(outcome="perfect_block")),
                           ("wrong_target",resolved(target="other")),("pending",resolved(result_seq=None))):
            self.assertEqual(self.power(row),(None,reason))

    def test_same_tick_strict_prefix_and_delayed_delivery(self):
        source=resolved(result_seq=7)
        self.assertEqual(self.power(source,24,7),(None,"pending"))
        self.assertEqual(self.power(source,24,8),(True,"known"))
        delayed=resolved(available_tick=27)
        self.assertEqual(self.power(delayed,26),(None,"delayed"))
        self.assertEqual(self.power(delayed,27),(True,"known"))

    def test_unresolved_swing_not_a_completed_exchange(self):
        first=resolved()
        pending=resolved(seq=6,result_seq=None)
        only_other=resolved(seq=4,target="other")
        self.assertIsNone(k.prior_resolution([pending,only_other],"a","b",8))
        self.assertIs(k.prior_resolution([first,pending],"a","b",8),first)

    def test_latest_unknown_masks_older_visible_hit_not_replaced_by_log(self):
        history=[resolved(),resolved(seq=5,type="counter",outcome=None)]
        for hidden in (-1,0,9):
            history[1].update(amount=hidden,damage=hidden,hit_roll=hidden)
            last=k.prior_resolution(history,"a","b",8)
            self.assertIs(last,history[1])
            self.assertIsNone(self.power(last)[0])


class ExchangeSelectorTests(TestCase):
    def setUp(self):
        prior.NativeSelectorTests.setUp(self)
        self.actor.chain_previous_outcome=None
        p=k._Exchange.__new__(k._Exchange)
        p.__dict__.update(self.probe.__dict__)
        self.probe=p
        self.ctx.events=[None]*8
        self.configure((24,55))

    def configure(self,band):
        p=self.probe
        p.band=band
        p.enroll=band[1]
        p.first=None
        p.windows=[]
        self.actor.last_basic_attack_variant=None
        p.resolutions=[resolved(seq=1,tick=22),resolved(seq=3,tick=23,own="b",target="a")]

    def at(self,tick,policy="jab"):
        self.ctx.current_tick=tick
        self.probe.witness.decided["a"][0]=tick
        self.probe.policy=policy
        return self.probe.select(**self.args).variant

    def test_band_edges_inclusive_and_nonoverlapping(self):
        for band in k.BANDS:
            for t,expected in ((band[0]-1,False),(band[0],True),(band[1],True),(band[1]+1,False)):
                self.configure(band)
                self.at(t)
                self.assertEqual(self.probe.windows[0]["applied"],expected)

    def test_single_native_call_no_extra_draw_or_later_intervention(self):
        spy=Mock(return_value="cross")
        before=self.ctx.rng.getstate()
        with patch.object(k.old.variants,"_deterministic_index",wraps=k.old.variants._deterministic_index) as index:
            self.at(24,("F",spy))
            self.actor.last_basic_attack_variant=None
            self.at(45,("F",spy))
            self.assertEqual(index.call_count,2)
        spy.assert_called_once_with(True)
        self.assertEqual(self.ctx.rng.getstate(),before)
        a,b=self.probe.windows
        self.assertTrue(a["applied"])
        self.assertFalse(b["applied"])
        self.assertEqual(b["native"],b["selected"])

    def test_missing_incoming_defers_but_unknown_consumes_opportunity(self):
        self.probe.resolutions.pop()
        self.probe.resolutions[0].update(outcome="perfect_block")
        spy=Mock(return_value="jab")
        self.at(24,("F",spy))
        spy.assert_not_called()
        self.actor.last_basic_attack_variant=None
        self.probe.resolutions.append(resolved(5,25,"b","a"))
        self.at(25,("F",spy))
        w=self.probe.windows[-1]
        self.assertTrue(w["applied"])
        self.assertIsNone(w["request"])
        self.assertEqual(w["native"],w["selected"])
        self.actor.last_basic_attack_variant=None
        self.at(27,("F",spy))
        spy.assert_called_once_with(None)

    def test_unknown_feedback_does_not_disable_stamina_or_constants(self):
        for policy in ("jab","cross",("S",Mock(return_value="cross"))):
            self.configure((24,55))
            self.probe.resolutions[0].update(visible=False,available_tick=None,visible_tick=None)
            self.at(25,policy)
            w=self.probe.windows[0]
            self.assertIsNone(w["feedback"])
            self.assertTrue(w["applied"])
            if isinstance(policy,tuple):
                policy[1].assert_called_once_with(dict(sta=83.0,cap=100.0))
            self.assertEqual(w["request"],policy if type(policy) is str else "cross")

    def test_native_match_and_invalid_request_are_not_retried(self):
        for action in ("same","invalid",None):
            self.configure((24,55))
            self.at(28,action)
            self.actor.last_basic_attack_variant=None
            self.at(32,"jab")
            a,b=self.probe.windows
            self.assertEqual(a["native"],a["selected"])
            self.assertTrue(a["applied"])
            self.assertFalse(b["applied"])

    def test_paired_recording_is_independent_and_only_F_controls(self):
        for value in ("miss","perfect_block"):
            self.configure((24,55))
            self.probe.resolutions[0].update(outcome=value)
            f,s=Mock(return_value="cross"),Mock(return_value="jab")
            self.at(25,("FS",(f,s)))
            self.actor.last_basic_attack_variant=None
            self.at(30,("FS",(f,s)))
            f.assert_called_once_with(False if value=="miss" else None)
            s.assert_called_once_with(dict(sta=83.0,cap=100.0))
            first,second=self.probe.windows
            self.assertEqual(first["request"],"cross" if value=="miss" else None)
            self.assertFalse(second["applied"])

    def test_tired_injury_repeat_and_forced_vetoes_stand(self):
        checks=dict(ready=True,clear=True,visible=True,line=True,range=True,planner=True,injured=False,forced=False)
        gate=k.old._gate
        pool=["jab","cross","jab","hook"]
        self.assertEqual(gate(pool,pool,list(set(pool)),"jab",k.PAIR,dict(checks,injured=True)),"injury")
        self.assertEqual(gate(pool,pool,list(set(pool)),"jab",k.PAIR,dict(checks,forced=True)),"forced")
        self.assertEqual(gate(pool,k.old._slots(pool,"cross"),pool,"jab",k.PAIR,checks),"repeat")
        self.actor.snapshot.stamina_base=10
        self.actor.stamina=nextafter(7.,0.)
        self.at(38)
        self.assertFalse(self.probe.windows[0]["applied"])
        self.assertNotIn("cross",self.probe.windows[0]["legal"])

    def test_restoration_after_failed_decision(self):
        index=k.old.variants._deterministic_index
        preview=k.old.variants.preview_basic_attack_variant
        callback=Mock(side_effect=RuntimeError("fixture"))
        with self.assertRaises(RuntimeError):self.at(46,("F",callback))
        self.assertIs(k.old.variants._deterministic_index,index)
        self.assertIs(k.old.variants.preview_basic_attack_variant,preview)
        self.assertEqual(self.probe.policy,("F",callback))
        self.assertEqual(self.probe.enroll,55)
        self.assertIsNone(self.actor.last_basic_attack_variant)
