"""Offline tests; no network calls, no database writes."""
import unittest
import json
from types import SimpleNamespace as N
from . import sheet_host_notes as m


def response(text='VERIFIED\nA factual host paragraph.',url='https://example.org/article',status='completed',searched=True):
    output=[N(type='web_search_call',status='completed')] if searched else []
    output.append(N(type='message',content=[N(annotations=[N(type='url_citation',url=url)])]))
    return N(status=status,output_text=text,output=output)


class NotesTests(unittest.TestCase):
    def setUp(self):
        m.ATTEMPTS.clear()
        self.p=dict(slot='R1Q1',category='Science',question='Test question?',correct='Test answer',special=False,notes='',confirm_paid_research=True)
        self.calls=[]
    def factory(self,**kw):
        self.assertEqual(kw,{'timeout':45.0,'max_retries':0})
        owner=self
        class Client:
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def create(self,**args):
                owner.calls.append(args)
                return response()
            responses=property(lambda self:self)
        return Client()
    def test_one_request(self):
        result=m.research(self.p,self.factory)
        self.assertEqual(result['status'],'researched')
        self.assertIn('https://example.org/article',result['sources'])
        self.assertNotIn('https://example.org/article',result['notes'])
        self.assertEqual(len(self.calls),1)
        args=self.calls[0]
        self.assertEqual(args['max_tool_calls'],1)
        self.assertEqual(args['tools'][0]['type'],'web_search')
        self.assertEqual(args['tool_choice'],'required')
        self.assertIs(args['store'],False)
        self.assertIn('Test answer',args['input'])
    def test_bad_payloads(self):
        for key,value in [('notes','Manual notes'),('special',True),('confirm_paid_research',False),('slot','R9Q1'),('correct',''),('question','x'*3001)]:
            with self.subTest(key=key),self.assertRaises(ValueError):m.research(dict(self.p,**{key:value}),self.factory)
        self.assertEqual(self.calls,[])
    def test_no_verified_notes_without_search(self):
        for r in [response(searched=False),response(text='UNVERIFIED\nNo.'),response(text='VERIFIED'),response(status='incomplete'),response(url='https://example.org/'),response(url='javascript:alert(1)')]:
            with self.subTest(r=r):
                self.assertEqual(m.parse_response(r)['notes'],'')
                self.assertEqual(m.parse_response(r)['status'],'unverified')
    def test_url_dedup(self):
        r=response();r.output[-1].content[0].annotations*=3
        self.assertEqual(m.parse_response(r)['sources'].count('https://example.org/article'),1)
    def test_citation_tracking_removed_and_notes_clean(self):
        r=response('VERIFIED\nFact. ([Source](https://example.org/article?utm_source=openai))',url='https://example.org/article?id=1&utm_source=openai#ref')
        result=m.parse_response(r)
        self.assertEqual(result['notes'],'Fact.')
        self.assertEqual(result['sources'],['https://example.org/article?id=1#ref'])
    def test_hourly_guard(self):
        m.ATTEMPTS[:]=[m.time.monotonic()]*m.MAX_REQUESTS_PER_HOUR
        with self.assertRaises(m.ResearchUnavailable):m.research(self.p,self.factory)
        self.assertEqual(self.calls,[])
    def test_concurrency_guard(self):
        m.LOCK.acquire()
        try:
            with self.assertRaises(m.ResearchUnavailable):m.research(self.p,self.factory)
        finally:m.LOCK.release()
        self.assertEqual(self.calls,[])
    def test_api_failure_no_retry(self):
        def broken(**kw):
            self.calls.append(kw)
            raise RuntimeError('DO NOT LEAK')
        with self.assertRaises(m.ResearchUnavailable) as e:m.research(self.p,broken)
        self.assertNotIn('DO NOT LEAK',str(e.exception))
        self.assertEqual(len(self.calls),1)
        self.assertFalse(m.LOCK.locked())
    def test_combined_songs_are_not_host_notes(self):
        song=dict(title='Mercury Blues',artist='Alan Jackson',genre='Country',connection='Mercury in title')
        r=response('VERIFIED\nA factual host paragraph.\nSONG_SUGGESTIONS_JSON\n'+json.dumps([song,song]))
        result=m.parse_response(r)
        self.assertEqual(result['songs'],[song])
        self.assertNotIn('Mercury Blues',result['notes'])
        self.assertIn('https://example.org/article',result['sources'])
        self.assertNotIn('https://example.org/article',result['notes'])
    def test_bad_songs_preserve_notes(self):
        for bad in ['not JSON','null','{}','[null,{}, {"title":"x"}]']:
            result=m.parse_response(response('VERIFIED\nA factual host paragraph.\nSONG_SUGGESTIONS_JSON\n'+bad))
            self.assertEqual(result['status'],'researched')
            self.assertEqual(result['songs'],[])
            self.assertNotIn('SONG_SUGGESTIONS_JSON',result['notes'])
    def test_song_cap_and_validation(self):
        songs=[dict(title=str(i),artist='Artist',genre='Rock',connection='Link') for i in range(5)]
        songs.insert(0,dict(songs[0],connection='bad\nline'))
        self.assertEqual(m.parse_songs(json.dumps(songs)),songs[1:4])
    def test_songs_only_never_returns_notes(self):
        song=dict(title='Song',artist='Artist',genre='Rock',connection='Link')
        result=m.parse_response(response('SONG_SUGGESTIONS_JSON\n'+json.dumps([song])),songs_only=True)
        self.assertEqual(result['songs'],[song])
        self.assertEqual(result['notes'],'')
        self.assertEqual(result['status'],'songs_only')
        self.assertEqual(m.parse_response(response(),songs_only=True)['notes'],'')
        self.assertEqual(m.parse_response(response(searched=False),songs_only=True)['status'],'unverified')
    def test_songs_only_one_request_and_guards(self):
        result=m.research(dict(self.p,mode='songs_only'),self.factory)
        self.assertEqual(result['notes'],'')
        self.assertEqual(len(self.calls),1)
        self.assertIn('Do not return host notes',self.calls[0]['input'])
        self.assertEqual(self.calls[0]['max_tool_calls'],1)
        with self.assertRaises(ValueError):m.research(dict(self.p,mode='bogus'),self.factory)
        with self.assertRaises(ValueError):m.research(dict(self.p,mode='songs_only',special=True),self.factory)
        self.assertEqual(len(self.calls),1)
    def test_unverified_does_not_return_songs(self):
        result=m.parse_response(response('UNVERIFIED\nSONG_SUGGESTIONS_JSON\n[]'))
        self.assertEqual(result['status'],'unverified')
        self.assertEqual(result['notes'],'')
    def test_final_wager_eligible(self):
        self.assertEqual(m.research(dict(self.p,slot='R4Q6'),self.factory)['status'],'researched')

class PicturesTests(unittest.TestCase):
    def setUp(self):
        m.ATTEMPTS.clear()
        self.payload=dict(slot='R1Q1',category='Science',question='Closest planet?',correct='Mercury',special=False,notes='',confirm_paid_research=True,mode='notes_songs_pictures')
        self.song=dict(title='Mercury Blues',artist='Alan Jackson',genre='Country',connection='Answer in title')
    def pic(self,n=1,source='https://example.org/other'):
        return dict(type='image_result',image_url=f'https://example.org/image{n}.jpg',source_website_url=source,thumbnail_url=f'https://example.org/thumb{n}.jpg',caption='Planet')
    def raw(self,pictures):
        return dict(status='completed',output=[dict(type='web_search_call',status='completed',results=pictures),dict(type='message',content=[dict(type='output_text',text='VERIFIED\nA factual host paragraph.\nSONG_SUGGESTIONS_JSON\n'+json.dumps([self.song]),annotations=[dict(type='url_citation',url='https://example.org/article')])])])
    def test_combined_one_raw_request(self):
        calls=[];data=self.raw([self.pic()])
        class Client:
            def __enter__(self):return self
            def __exit__(self,*args):pass
            responses=property(lambda self:self)
            with_raw_response=property(lambda self:self)
            def create(self,**kwargs):
                calls.append(kwargs)
                return N(http_response=N(json=lambda:data))
        result=m.research(self.payload,lambda **kw:Client())
        self.assertEqual(len(calls),1)
        self.assertEqual(calls[0]['max_tool_calls'],1)
        self.assertEqual(calls[0]['extra_body']['tools'][0]['search_content_types'],['text','image'])
        self.assertEqual(calls[0]['extra_body']['include'],['web_search_call.results'])
        self.assertEqual(result['status'],'researched')
        self.assertEqual(result['songs'],[self.song])
        self.assertEqual(len(result['pictures']),1)
        self.assertNotIn('image1',result['notes'])
    def test_missing_bad_metadata_preserves_text_and_songs(self):
        for bad in (None,{},'garbage',[None,{'type':'image_result'}, {'type':'text_result','image_url':'https://example.org/fake.jpg'}]):
            result=m.parse_combined(self.raw(bad))
            self.assertEqual(result['status'],'researched')
            self.assertEqual(result['songs'],[self.song])
            self.assertEqual(result['pictures'],[])
    def test_rank_dedupe_and_limit(self):
        data=self.raw([self.pic(1),self.pic(1),self.pic(2),self.pic(3),self.pic(4,'https://example.org/article')])
        result=m.parse_combined(data)
        self.assertEqual([r['image_url'] for r in result['pictures']],[self.pic(4)['image_url'],self.pic(1)['image_url'],self.pic(2)['image_url']])
    def test_unsafe_urls(self):
        for url in ['javascript:alert(1)','http://example.org/a','https://user:pass@example.org/a','https://127.0.0.1/a','https://localhost/a','https://test.internal/a','https://example.org:8080/a','https://example.org/a b','https://example.org/']:
            self.assertEqual(m.public_https(url),'',url)
        bad=dict(self.pic(),thumbnail_url='javascript:alert(1)')
        self.assertEqual(m.parse_pictures(self.raw([bad]))[0]['thumbnail_url'],'')
    def test_pictures_only_preserves_no_notes(self):
        result=m.parse_combined(self.raw([self.pic()]),pictures_only=True)
        self.assertEqual(result['status'],'pictures_only')
        self.assertEqual(result['notes'],'')
        self.assertNotIn('songs',result)
        self.assertEqual(len(result['pictures']),1)
    def test_unverified_and_incomplete(self):
        data=self.raw([self.pic()]);data['output'][1]['content'][0]['text']='UNVERIFIED'
        self.assertEqual(m.parse_combined(data)['pictures'],[])
        data['status']='incomplete'
        self.assertEqual(m.parse_combined(data,pictures_only=True)['pictures'],[])
    def test_modes_validate_guards(self):
        m.validate(self.payload)
        m.validate(dict(self.payload,mode='pictures_only'))
        with self.assertRaises(ValueError):m.validate(dict(self.payload,special=True))
        with self.assertRaises(ValueError):m.validate(dict(self.payload,notes='manual'))

if __name__=='__main__':unittest.main()
