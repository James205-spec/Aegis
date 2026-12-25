"""Knowledge graph ("Wissensnetz"): what Ægis remembers about people, places, topics and companies, and how it hangs
together with the databases, chats, dossiers and notes.

- ``store``     nodes, facts, links: reading and writing, name matching, merging, forgetting
- ``merken``    reads finished conversations in the background and stores what is worth remembering
- ``whatsapp``  reads imported WhatsApp chats, ``aufnahmen`` recordings (aegis/plaud)
- ``erinnern``  finds what fits a chat message and hands it to the model
- ``graph``     the picture: everything a user may see as nodes and edges
"""
