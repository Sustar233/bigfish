import unittest
from image_commands import parse
from image_batch import prompts_for

class CasualImageRequests(unittest.TestCase):
    def test_requests(self):
        cases = [('随便画点可爱的',1),('大肥鱼，来三张不同风格的',3),
                 ('小C，整几张治愈系壁纸',3),('给这段话配张图吧',1),
                 ('整一套夏天的头像',3),('来一组四张猫咪头像',4),
                 ('做两张复古海报',2),('画一张有三张桌子的插画',1),
                 ('画三只猫，拼成一张',1)]
        for text,n in cases:
            with self.subTest(text=text):
                self.assertEqual(parse(text),('generate',text))
                self.assertEqual(len(prompts_for(text)),n)

    def test_discussion(self):
        for text in ['最多能画几张？','先别画了','帮我想个头像提示词','我喜欢这种头像','来三张票','能不能给我解释这个词']:
            with self.subTest(text=text): self.assertIsNone(parse(text))
