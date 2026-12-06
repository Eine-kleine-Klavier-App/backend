"""MusicXML measures for the tests of the labels."""

# 4/4 with a quarter as one division: voice 1 holds a note, a rest and a half note; voice 2 a rest
# drawn where voice 1's rest is, a rest the score does not draw and a quarter note
TWO_VOICES: str = """
<measure number="1">
  <note default-x="10" default-y="-5"><pitch><step>C</step><octave>5</octave></pitch>
    <duration>1</duration><voice>1</voice><type>quarter</type><stem>up</stem><staff>1</staff></note>
  <note default-x="30" default-y="-20"><rest/><duration>1</duration><voice>1</voice>
    <type>quarter</type><staff>1</staff></note>
  <note default-x="50" default-y="-5"><pitch><step>E</step><octave>5</octave></pitch>
    <duration>2</duration><voice>1</voice><type>half</type><stem>up</stem><staff>1</staff></note>
  <backup><duration>4</duration></backup>
  <note print-object="no"><rest/><duration>1</duration><voice>2</voice><type>quarter</type>
    <staff>1</staff></note>
  <note default-x="30" default-y="-20"><rest/><duration>1</duration><voice>2</voice>
    <type>quarter</type><staff>1</staff></note>
  <note default-x="50" default-y="-30"><pitch><step>G</step><octave>4</octave></pitch>
    <duration>2</duration><voice>2</voice><type>half</type><stem>down</stem><staff>1</staff></note>
</measure>
"""
