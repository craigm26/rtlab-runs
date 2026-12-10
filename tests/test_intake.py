"""Issue parsing for intake.py, offline: the form body GitHub writes, and the ways a stranger can bend it."""
import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import intake

FORM = """### Result file

[mgb2-grid-40-0123456789.tgz](https://github.com/user-attachments/files/123456/mgb2-grid-40-0123456789.tgz)

### Name for the board

{name}

### Permission

- [X] I ran this in my own account, and the result file may be published under CC BY 4.0."""


class Parsing(unittest.TestCase):
    def test_form_sections(self):
        body = FORM.format(name='Ada')
        self.assertEqual(intake.board_name(intake.section(body, 'Name for the board')), 'Ada')
        self.assertEqual(len(intake.ATTACH.findall(intake.section(body, 'Result file'))), 1)

    def test_empty_name_is_anonymous(self):
        self.assertEqual(intake.board_name(intake.section(FORM.format(name='_No response_'), 'Name for the board')), 'anonymous')

    def test_names_that_are_not_plain(self):
        for n in ('see https://spam.example', '@someone', 'x' * 41, '[click](here)', '<b>hi</b>', 'www.example.com'):
            with self.assertRaises(ValueError, msg=n):
                intake.board_name(n)

    def test_links_elsewhere_are_not_attachments(self):
        for u in ('https://example.com/files/1/a.tgz', 'https://github.com.evil.io/user-attachments/files/1/a.tgz',
                  'https://raw.githubusercontent.com/x/y/main/a.tgz', 'https://github.com/user-attachments/files/1/a.zip'):
            self.assertEqual(intake.ATTACH.findall(u), [], u)
        self.assertEqual(intake.ATTACH.findall('https://github.com/craigm26/rtlab-runs/files/99/b.tar.gz'),
                         ['https://github.com/craigm26/rtlab-runs/files/99/b.tar.gz'])

    def test_lab_account_is_the_lab(self):
        self.assertEqual(intake.LAB['craigm26'], 'rtlab-lab')


if __name__ == '__main__':
    unittest.main()
