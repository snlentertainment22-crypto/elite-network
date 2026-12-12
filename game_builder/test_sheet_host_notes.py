"""Offline tests; no network calls, no database writes."""
import unittest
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
        self.assertIn('https://example.org/article',result['notes'])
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
        self.assertEqual(m.parse_response(r)['notes'].count('https://example.org/article'),1)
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
    def test_final_wager_eligible(self):
        self.assertEqual(m.research(dict(self.p,slot='R4Q6'),self.factory)['status'],'researched')

if __name__=='__main__':unittest.main()
