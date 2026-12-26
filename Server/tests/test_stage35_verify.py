"""Pure aggregation tests. Neither this test nor the reader starts a simulator."""
import unittest

from tests.stage35_verify import _cut, _index, _paired, _scoreboard, CONSTANTS


class RecountTests(unittest.TestCase):
    def test_same_tick_cut_and_inclusive_horizon(self):
        events = []
        for seq,t,actor,damage,hp in ((17,20,"me",9,9),(20,21,"them",8,8),
                                     (24,21,"me",6,6),(52,45,"me",7,3),(57,46,"them",4,4)):
            events.append(dict(actor=actor,target="them" if actor=="me" else "me",
                               seq=seq-2,start=t-1,type="ordinary",cost=6,
                               result_tick=t,result_seq=seq,damage=damage,hp_loss=hp))
        events.append(dict(actor="me",target="them",seq=48,start=45,type="chain",cost=8,
                           result_tick=None,result_seq=None,damage=0,hp_loss=0))
        flow=[dict(seq=s,tick=t,actor="me",reason=reason,delta=change) for s,t,reason,change in (
              (21,21,"dodge_attempt",-6),(22,21,"basic_attack_hook",-8),(25,22,"dodge_attempt",-6),
              (26,22,"idle",.9),(60,46,"dodge_attempt",-6))]
        score=_cut(dict(attacks=events,flow=flow),"me",22,45)
        self.assertEqual((score["incoming"],score["outgoing"],score["hp_dealt"]),(0,13,9))
        self.assertEqual(score["score"],12.88)
        self.assertEqual((score["chain_sta"],score["dodge_sta"],score["spent"],score["regen"]),(8,6,14,.9))

    def test_death_clipping_changes_hp_not_damage_score(self):
        lethal=dict(actor="enemy",target="me",seq=21,start=13,type="ordinary",cost=6,
                    result_tick=14,result_seq=24,damage=12,hp_loss=1)
        score=_cut(dict(attacks=[lethal],flow=[]),"me",20,37)
        self.assertEqual((score["score"],score["hp_margin"]),(-12,-1))

    def test_tied_controls_and_exact_hindsight_gate(self):
        grouped=[{k:dict(score=score) for k,score in zip(("native","stop","jab","cross","hook"),row)}
                 for row in ((0,2,0,0,0),(2,0,2,0,0))]
        result=_scoreboard(grouped,CONSTANTS["choice"])
        self.assertEqual(result["constant"],"stop")
        self.assertTrue(result["gate"])
        self.assertEqual(result["gain"],{"native":1,"stop":1})
        grouped[0]["native"]["score"]=.01
        self.assertFalse(_scoreboard(grouped,CONSTANTS["choice"])["gate"])
        self.assertIsNone(_scoreboard([],CONSTANTS["variant"])["gate"])

    def test_zero_window_and_repeated_player_not_dropped(self):
        pairs=[]
        for hero,enemy,opportunity,diff in ((0,1,True,6),(0,2,False,0),(1,3,False,0)):
            pairs.append((dict(learner=hero,opponent=enemy,has_window=opportunity),
                          dict(rule=dict(score=diff),native=dict(score=0))))
        x=_paired(pairs,"native")
        self.assertEqual((x["n"],x["windows"],x["paired_mean"],x["conditional_mean"]),(3,1,2,6))
        self.assertEqual(x["by_learner"],{"0":3,"1":0})
        self.assertEqual(x["omit"],{"0":0,"1":3})
        pairs[-1][1]["rule"]["score"]=1
        with self.assertRaises(AssertionError):
            _paired(pairs,"native")

    def test_duplicate_input_ids_are_invalid(self):
        with self.assertRaises(AssertionError):
            _index([{"id":"a"},{"id":"a"}],lambda item:item["id"])
