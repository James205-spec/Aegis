"""Zeilen im Aufbau echter Hugging-Face-Datensätze (Spalten und Schreibweisen wie am 2026-11-30 auf huggingface.co
nachgesehen), Inhalte erfunden: Firmen und Personen gibt es nicht, Domains enden auf .example."""
from __future__ import annotations

import json

SEARCH_SCHEMA = {"type": "function", "function": {
    "name": "search_web", "description": "Search the web.",
    "parameters": {"type": "object", "properties": {"q": {"type": "string"}, "num": {"type": "integer"}},
                   "required": ["q"]}}}
CRAWL_SCHEMA = {"type": "function", "function": {
    "name": "crawl_page", "description": "Read a page.",
    "parameters": {"type": "object", "properties": {"link": {"type": "string"}}, "required": ["link"]}}}

# NousResearch/hermes-function-calling-v1 (func_calling): conversations mit from/value, <tool_call> im Text
HERMES = {"id": "1", "category": "Research", "subcategory": "Company", "task": "Find founder",
          "tools": json.dumps([SEARCH_SCHEMA, CRAWL_SCHEMA]),
          "conversations": [
              {"from": "system", "value": "You are a function calling AI model. You are provided with function "
                                          "signatures within <tools> </tools> XML tags.\n<tools>\n"
                                          + json.dumps([SEARCH_SCHEMA, CRAWL_SCHEMA]) + "\n</tools>\nFor each "
                                          "function call return a json object within <tool_call> </tool_call> tags"},
              {"from": "human", "value": "Who founded Polarstern Logistik and where is it based?"},
              {"from": "gpt", "value": "<tool_call>\n{\"name\": \"search_web\", \"arguments\": {\"q\": \"Polarstern "
                                       "Logistik Gründer\", \"num\": 5}}\n</tool_call>\n<tool_call>\n{\"name\": "
                                       "\"crawl_page\", \"arguments\": {\"link\": \"https://polarstern.example/impressum"
                                       "\"}}\n</tool_call>\n"},
              {"from": "tool", "value": "<tool_response>\n{\"name\": \"search_web\", \"content\": {\"results\": "
                                        "[\"Polarstern Logistik wurde 2014 von Tove Brandt gegründet\"]}}\n"
                                        "</tool_response>\n<tool_response>\n{\"name\": \"crawl_page\", \"content\": "
                                        "\"Polarstern Logistik GmbH, Hafenstraße 4, 24103 Kiel\"}\n</tool_response>\n"},
              {"from": "gpt", "value": "Polarstern Logistik was founded in 2014 by Tove Brandt and is based in Kiel."}]}

# Hermes func_calling_singleturn: endet mit dem Aufruf
HERMES_SINGLE = {"id": "2", "tools": json.dumps([SEARCH_SCHEMA]), "conversations": [
    {"from": "system", "value": "You are a function calling AI model.\n<tools>\n" + json.dumps([SEARCH_SCHEMA])
                                + "\n</tools>"},
    {"from": "human", "value": "Search for news about Nordlicht Energie."},
    {"from": "gpt", "value": "<tool_call>\n{\"name\": \"search_web\", \"arguments\": {\"q\": \"Nordlicht Energie "
                             "news\"}}\n</tool_call>"}]}

# Salesforce/xlam-function-calling-60k: query/answers/tools als JSON-Text, Angaben im xLAM-Stil
XLAM = {"id": 0, "query": "Look up the domains polarstern.example and nordlicht.example.",
        "answers": json.dumps([{"name": "whois_lookup", "arguments": {"domain_name": "polarstern.example"}},
                               {"name": "whois_lookup", "arguments": {"domain_name": "nordlicht.example"}}]),
        "tools": json.dumps([{"name": "whois_lookup", "description": "WHOIS data for a domain.",
                              "parameters": {"domain_name": {"description": "The domain.", "type": "str"},
                                             "raw": {"description": "Raw output.", "type": "bool, optional",
                                                     "default": False}}}])}

# Team-ACE/ToolACE: system mit JSON-Liste, Aufrufe in Python-Schreibweise, Namen mit Leerzeichen
TOOLACE = {"system": "You are an expert in composing functions. Here is a list of functions in JSON format that you "
                     "can invoke:\n" + json.dumps([
                         {"name": "Company Register Search", "description": "Search a company register.",
                          "parameters": {"type": "dict", "properties": {"name": {"type": "string",
                                                                                  "description": "Company"}},
                                         "required": ["name"]}, "required": None},
                         {"name": "GetWeather", "description": "Weather.",
                          "parameters": {"type": "dict", "properties": {"city": {"type": "string"}},
                                         "required": ["city"]}, "required": None}])
                     + ". \nShould you decide to return the function call(s), put it in the format of "
                       "[func1(params_name=params_value)]",
           "conversations": [
               {"from": "user", "value": "Is Möwe Bau GmbH registered?"},
               {"from": "assistant", "value": "[Company Register Search(name=\"Möwe Bau GmbH\")]"},
               {"from": "tool", "value": "[{\"name\": \"Company Register Search\", \"results\": {\"found\": true, "
                                         "\"court\": \"Amtsgericht Kiel\"}}]"},
               {"from": "assistant", "value": "Yes, Möwe Bau GmbH is registered at the Amtsgericht Kiel."},
               {"from": "user", "value": "And the weather in Kiel?"},
               {"from": "assistant", "value": "[GetWeather(city=\"Kiel\")]"},
               {"from": "tool", "value": "[{\"name\": \"GetWeather\", \"results\": {\"temp\": 7}}]"},
               {"from": "assistant", "value": "It is 7 °C in Kiel."}]}

# Salesforce/APIGen-MT-5k: ShareGPT mit function_call/observation, system und tools als eigene Spalten
APIGEN = {"system": "# Agent Policy\nOnly look up public company records.",
          "tools": json.dumps([{"name": "get_company", "description": "Company record.",
                                "parameters": {"type": "object", "properties": {"company_id": {"type": "string"}},
                                               "required": ["company_id"]}}]),
          "conversations": [
              {"from": "human", "value": "Please check company HRB 4711."},
              {"from": "function_call", "value": "{\"name\": \"get_company\", \"arguments\": {\"company_id\": "
                                                 "\"HRB 4711\"}}"},
              {"from": "observation", "value": "{\"name\": \"Möwe Bau GmbH\", \"city\": \"Kiel\"}"},
              {"from": "gpt", "value": "HRB 4711 is Möwe Bau GmbH in Kiel."}]}

# Agent-Ark/Toucan-1.5M: messages als JSON-Text, function_call/role function, Text und Aufruf getrennt
TOUCAN = {"uuid": "u1", "subset_name": "single-turn-original", "question": "Research Polarstern Logistik",
          "available_tools": json.dumps([
              {"type": "function", "function": {"name": "exa-search-web_search_exa", "description": "Exa search.",
                                                "parameters": {"type": "object", "properties": {
                                                    "query": {"type": "string"}, "numResults": {"type": "number"}},
                                                    "required": ["query"]}}},
              {"type": "function", "function": {"name": "office-word-create_document", "description": "Word.",
                                                "parameters": {"type": "object", "properties": {
                                                    "filename": {"type": "string"}}, "required": ["filename"]}}}]),
          "target_tools": "web_search_exa",
          "messages": json.dumps([
              {"role": "system", "content": "<|im_system|>tool_declare<|im_middle|>[{\"type\": \"function\"}]"},
              {"role": "user", "content": "What does Polarstern Logistik do?"},
              {"role": "assistant", "content": "I'll search for that."},
              {"role": "assistant", "content": "", "function_call": {
                  "name": "exa-search-web_search_exa",
                  "arguments": "{\"query\": \"Polarstern Logistik\", \"numResults\": 3}"}},
              {"role": "function", "name": "exa-search-web_search_exa",
               "content": "Polarstern Logistik ships goods across the Baltic Sea."},
              {"role": "assistant", "content": "Polarstern Logistik is a Baltic shipping company."}])}

# allenai/Dolci-Instruct-SFT-Tool-Use: functions am Systemtext, function_calls als Python-Zeilen, Rolle environment
DOLCI = {"id": "d1", "dataset_source": "mix", "messages": [
    {"role": "system", "content": "You are a helpful function-calling AI assistant.", "function_calls": None,
     "functions": json.dumps([{"type": "function", "function": {
         "name": "geo.distance", "description": "Distance between cities.",
         "parameters": {"type": "object", "properties": {"a": {"type": "string"}, "b": {"type": "string"}}}}}])},
    {"role": "user", "content": "How far is Kiel from Lübeck and from Hamburg?", "function_calls": None,
     "functions": None},
    {"role": "assistant", "content": None, "function_calls": "geo.distance(a=\"Kiel\", b=\"Lübeck\")\n"
                                                              "geo.distance(a=\"Kiel\", b=\"Hamburg\")",
     "functions": None},
    {"role": "environment", "content": "{\"km\": 81}\n{\"km\": 97}", "function_calls": None, "functions": None},
    {"role": "assistant", "content": "Lübeck is 81 km away, Hamburg 97 km.", "function_calls": None,
     "functions": None}]}

# glaiveai/glaive-function-calling-v2: alles Text, Angaben als Text in einfachen Anführungszeichen
GLAIVE = {"system": "SYSTEM: You are a helpful assistant with access to the following functions. Use them if "
                    "required -\n{\n    \"name\": \"get_news\",\n    \"description\": \"Latest news\",\n    "
                    "\"parameters\": {\"type\": \"object\", \"properties\": {\"country\": {\"type\": \"string\"}}, "
                    "\"required\": [\"country\"]}\n}\n",
          "chat": "USER: Any news from Denmark?\n\n\nASSISTANT: <functioncall> {\"name\": \"get_news\", \"arguments\": "
                  "'{\"country\": \"Denmark\"}'} <|endoftext|>\n\n\nFUNCTION RESPONSE: {\"headlines\": [\"Bridge "
                  "opens\"]}\n\n\nASSISTANT: The top story from Denmark: a bridge opens. <|endoftext|>\n\n\n"}

# PersonalAILab/AFM-WebAgent-SFT-Dataset: instruction/input/output mit Tags
AFM = {"domain": "multihop", "is_train": True, "instruction": "You can only use the following 8 functions ...",
       "input": "Are Polarstern Logistik and Möwe Bau based in the same city?",
       "output": "<think>I need both cities.</think><plan>1. Search Polarstern. 2. Search Möwe Bau.</plan>"
                 "<web_search>Polarstern Logistik Sitz</web_search>\n\n<observation>Polarstern Logistik GmbH, Kiel"
                 "</observation><think>Now Möwe Bau.</think><crawl_page>https://moewe-bau.example/impressum | "
                 "https://moewe-bau.example/kontakt</crawl_page>\n\n<observation>Möwe Bau GmbH, Kiel</observation>"
                 "<reflection>good</reflection><answer>Yes, both are based in Kiel.</answer>"}

# Search-R1-Stil: <search> und <information>
SEARCH_R1 = {"question": "Where is Nordlicht Energie based?",
             "response": "<think>search</think><search>Nordlicht Energie Sitz</search><information>Nordlicht "
                         "Energie AG, Flensburg</information><answer>Flensburg</answer>"}

# Plain ReAct-Text: Ergebnis kommt als Nutzer-Nachricht zurück
REACT = {"messages": [
    {"role": "user", "content": "Task: Find the address of Möwe Bau.\nPlease research this using web search."},
    {"role": "assistant", "content": "I'll search for this.\n\nAction: web_search\nQuery: Möwe Bau Adresse"},
    {"role": "user", "content": "Search Results: [{\"title\": \"Möwe Bau\", \"content\": \"Werftweg 2, Kiel\"}]"},
    {"role": "assistant", "content": "Möwe Bau is located at Werftweg 2, Kiel."}], "metadata": {"model": "x"}}

# nvidia/When2Call (train_sft): Werkzeuge angeboten, keins genutzt; tools als Liste von JSON-Texten
WHEN2CALL = {"tools": [json.dumps({"name": "get_station", "description": "Charging stations.",
                                   "parameters": {"type": "dict", "properties": {
                                       "lat": {"type": "int", "default": "0"}}}, "required": ["lat"]})],
             "messages": [{"role": "user", "content": "What is trending in Kiel today?"},
                          {"role": "assistant", "content": "I can't look up trending topics with the tools I have."}]}

# NVIDIA-Stil <TOOLCALL>
NV = {"tools": [json.dumps({"name": "lookup", "description": "Lookup.",
                            "parameters": {"type": "object", "properties": {"q": {"type": "string"}}}})],
      "messages": [{"role": "user", "content": "Look up Kiel."},
                   {"role": "assistant", "content": "<TOOLCALL>[{\"name\": \"lookup\", \"arguments\": {\"q\": \"Kiel\"}}]"
                                                    "</TOOLCALL>"}]}

# Frage mit belegter Antwort, kein Lösungsweg (TaskCraft, WebWalkerQA …)
TASKCRAFT = {"query": "In which year was Polarstern Logistik founded?", "golden_answer": "2014",
             "domain": "web", "tool_call_names": ["web_search"]}
