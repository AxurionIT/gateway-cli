import json
import queue
import unittest

from gateway_cli import helium, slim


class HeliumTests(unittest.TestCase):
    def test_registration_is_idempotent_and_preserves_other_agents(self):
        source = '{"acpAgents":{"peer":{"command":"other"}}}'
        source = slim.prepare(source, set(slim.DEFAULT_MODELS.values()), 'astra-coding', {})
        bridge = ['runtime','app.pyz','_helium-acp','agy']
        result = slim.enable_helium(source, bridge)
        self.assertEqual(slim.enable_helium(result, bridge),result)
        config = json.loads(result)
        agent = config['acpAgents']['helium']
        self.assertEqual(agent['permissionMode'], 'ask')
        self.assertIn('@fixer', agent['orchestratorPrompt'])
        self.assertEqual([agent['command'], *agent['args']], bridge)
        self.assertEqual(config['acpAgents']['peer'], {'command':'other'})
        self.assertEqual(config['presets']['axurion']['fixer']['model'], 'axurion/axurion-coding')
        with self.assertRaises(ValueError):
            slim.enable_helium(source.replace('"peer"', '"helium"'), bridge)

    def simulate(self, effort):
        events = queue.Queue()
        outbound, inbound = [], []
        session = {'sessionId':'abc'}
        prompt = {'id':3,'method':'session/prompt','params':session}
        permission = {'id':42,'method':'session/request_permission','params':session}
        events.put((True, {'id':1,'method':'session/new'}))

        def agent(msg):
            outbound.append(msg)
            if msg.get('method') == 'session/new':
                events.put((False, {'id':1,'result':session.copy()}))
            elif msg.get('method') == 'session/set_config_option':
                options = [{'id':'model','currentValue':'gemini-helium'}]
                if msg['params']['configId'] == 'thought_level':
                    options.append({'id':'thought_level','currentValue':effort})
                events.put((False, {'id':msg['id'],'result':{'configOptions':options}}))
            elif msg == prompt:
                events.put((False, permission))
            elif msg.get('id') == 42:
                events.put((True,None))

        def client(msg):
            inbound.append(msg)
            if 'error' in msg:
                events.put((True,None))
            elif msg['id'] == 1:
                events.put((True, {'id':2,'method':'session/set_config_option',
                                   'params':dict(session,configId='model',value='gemini-helium')}))
            elif msg['id'] == 2:
                events.put((True, prompt))
            elif msg == permission:
                events.put((True,{'id':42,'result':{'outcome':'cancelled'}}))

        helium.relay(events,agent,client)
        return outbound, inbound

    def test_pins_before_prompt_and_relays_permissions(self):
        outbound,inbound = self.simulate('high')
        self.assertEqual([m['params']['value'] for m in outbound[1:3]], ['gemini-helium','high'])
        self.assertEqual(outbound[3]['method'],'session/prompt')
        self.assertEqual(inbound[-1]['method'],'session/request_permission')
        self.assertEqual(outbound[-1]['result']['outcome'],'cancelled')

    def test_wrong_effort_aborts_before_task(self):
        outbound,inbound = self.simulate('low')
        self.assertIn('error',inbound[-1])
        self.assertNotIn('session/prompt',[m.get('method') for m in outbound])
