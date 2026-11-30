"""Pitch description vocabulary shared by ingestion and statistics."""
SWING = frozenset({'swinging_strike','swinging_strike_blocked','foul','foul_tip',
                   'hit_into_play','hit_into_play_no_out','hit_into_play_score',
                   'missed_bunt','foul_bunt','bunt_foul_tip','swinging_pitchout'})
WHIFF = frozenset({'swinging_strike','swinging_strike_blocked','foul_tip','missed_bunt',
                   'swinging_pitchout'})
CONTACT = frozenset({'foul','foul_bunt','bunt_foul_tip',
                     'hit_into_play','hit_into_play_no_out','hit_into_play_score'})
IN_PLAY = frozenset({'hit_into_play','hit_into_play_no_out','hit_into_play_score'})
