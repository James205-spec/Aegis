# Knowledge base routing, contacts and filing (since 0.23.0)

Before every chat answer Ægis picks the knowledge bases that match the message (`aegis/rag/routing.py`).

| Knowledge base | When it is used in the chat |
|---|---|
| General (no people, setting “Automatic” or “Always”) | always |
| About people (people entered, contact linked or name = contact) | only when the message is about that person |
| “Only on a match” | only when a person or a keyword appears |

- **Recognition** without a language model: names, nicknames/aliases of the WhatsApp contacts, possessives (“Mum’s”), unique
  first names, keywords (also as word beginnings), knowledge base names. Ambiguous first names → Ægis asks.
- **Follow-up questions:** the person mentioned last stays in focus (`conversations.kb_focus`) until another one is named.
- **Priority:** your own selection below the input field, then “in all knowledge bases”, then automatic.
- **Mentioned contacts:** their WhatsApp contact file is added to the context automatically (at most three).
- **Tools:** `search_knowledge`, `read_document`, `list_knowledge_bases` respect the selection; `whatsapp_search`/
  `whatsapp_contact` use the recognised contact when none is given.

## Linking contacts

Table `kb_contacts` (key `kb_id:contact_id`, private per user). Interface: the knowledge base dialog (“About a person”), the contact page in the WhatsApp agent, “Link contacts” for non-admins. API:
`PUT /api/kb/{id}/contacts`, `GET|PUT /api/kb/contact/{contact_id}`. Chat: tool `link_knowledge`.

## Filing created documents

`create_file` also files the document in a knowledge base if exactly one matching knowledge base with “Store documents created by Ægis here” was recognised (folder `Von Ægis/`,
`documents.origin = 'aegis'`, origin in `documents.source`). Otherwise on purpose with `save_to_knowledge`. Finding them:
`GET /api/kb/created`, `POST /api/kb/search` with `origin: "aegis"`, the filter in the knowledge base, tool
`find_created_documents`, Telegram `/wissen Name`.

## Chat & Telegram

Tools: `knowledge_base_settings` (admins: create, people, keywords, selection, filing, contacts), `link_knowledge`,
`save_to_knowledge`, `find_created_documents`. Test without a conversation: `POST /api/kb/route`.

## Sync with the Pi

New columns have defaults, `kb_contacts` is synced automatically (text key, user reference is rewritten). Older peers ignore
unknown columns.

Tests: `tests/test_kb_routing.py`, `node e2e/datenbanken.mjs` (screenshots 180–187).
