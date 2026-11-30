"""Offline unit tests for final audit's core logic; no Flask/SQL/network needed."""
import importlib.util
from collections import Counter, defaultdict
from pathlib import Path
import unittest

FILE=Path(__file__).resolve().parents[1]/'tools'/'final_statcast_audit.py'
spec=importlib.util.spec_from_file_location('final_statcast_audit',FILE)
audit=importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)

class AuditTests(unittest.TestCase):
 def test_deterministic_sample_includes_targets(self):
  games=set(range(777000,779000))
  sample=audit.choose_sample(games,2025,6)
  self.assertEqual(sample,sorted(set(sample)))
  self.assertIn(777317,sample)
  self.assertIn(776907,audit.choose_sample(games|{776907},2025,6))

 def test_official_mapping_atbat_plus_one(self):
  local={(1,1):{'pitch_id':'111_1_1','batter_id':10,'pitcher_id':20,'events':None},
         (1,2):{'pitch_id':'111_1_2','batter_id':10,'pitcher_id':20,'events':'single'}}
  plays=[{'about':{'atBatIndex':0},'matchup':{'batter':{'id':10},'pitcher':{'id':20}},
          'result':{'eventType':'single'},'playEvents':[{'isPitch':True,'pitchNumber':1},
                                                      {'isPitch':True,'pitchNumber':2}]}]
  result=audit.compare_official_game(111,plays,local)
  self.assertEqual(result['status'],'PASS_SAMPLED_PITCH_IDS_AND_BATTERS')
  self.assertEqual(result['at_bat_index_offset_to_statcast'],1)
  self.assertEqual(result['mapped_pitch_events'],2)

 def test_low_mapping_is_not_pass(self):
  local={(12,1):{'pitch_id':'111_12_1','batter_id':10,'events':None}}
  plays=[{'about':{'atBatIndex':0},'playEvents':[{'isPitch':True,'pitchNumber':1}],
          'matchup':{'batter':{'id':10}}}]
  self.assertIn('INCONCLUSIVE',audit.compare_official_game(111,plays,local)['status'])

 def test_hard_flags_and_sequencing(self):
  data=dict(pitch_id='111_1_1',game_pk=111,at_bat_number=1,pitch_number=1,
            batter_id=10,pitcher_id=20,balls=0,strikes=0,outs_when_up=0,inning=1,
            batter_side='R',pitcher_throws='R',pitch_type='FF',pitch_family='Fastball',
            description='called_strike',events=None,bb_type=None,
            is_swing=False,is_whiff=False,is_contact=False,is_bbe=False)
  for field in audit.FLOAT_FIELDS: data[field]=None
  d={'rows':0,'critical':Counter(),'review':Counter(),'counts':Counter(),
     'tracked_field_non_null':Counter(),'pitch_type_counts':Counter(),
     'description_counts':Counter(),'events_counts':Counter(),
     'unique_batters':set(),'unique_pitchers':set()}
  last={'group':None,'pitch_num':0,'batter_id':None,'key':None}
  audit.summarize_local_row(data,2025,{111:{'season':2025,'game_type':'R'}},
                            {10,20},{(10,2025)},d,last,{},set(),defaultdict(dict),
                            lambda v:'Fastball')
  self.assertFalse(d['critical'])
  data=dict(data,pitch_id='111_1_3',pitch_number=3,is_whiff=True)
  audit.summarize_local_row(data,2025,{111:{'season':2025,'game_type':'R'}},
                            {10,20},{(10,2025)},d,last,{},set(),defaultdict(dict),
                            lambda v:'Fastball')
  self.assertEqual(d['review']['pitch_number_gap_within_pa'],1)
  self.assertEqual(d['critical']['incorrect_derived_event_flag'],1)

if __name__=='__main__':unittest.main()
