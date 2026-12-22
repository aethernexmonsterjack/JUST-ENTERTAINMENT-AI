from app.entertainment import reply
def test_help_menu():
 assert "/joke" in reply("help")
def test_fun_commands():
 for command in ["joke","shayari","riddle","quiz","truth","dare","fact","motivate","roast","pickup","caption","quote","coin","dice","8ball","compliment"]:
  assert reply(command)
def test_unknown_command():
 assert reply("something-unmapped") is None
