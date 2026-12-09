from langchain_core.chat_history import BaseChatMessageHistory
from langchain_core.messages import HumanMessage, AIMessage

from database.messages import get_messages, save_message

class SupabaseChatMessageHistory(BaseChatMessageHistory):
    def __init__(self, supabase, conversation_id):
        super().__init__()
        self.supabase = supabase
        self.conversation_id = conversation_id
    
    @property
    def messages(self):
        stored_messages = get_messages(supabase=self.supabase, conversation_id = self.conversation_id)
        
        #langchain format
        chat_messages  = []
        
        for message in stored_messages:
            if message['role'] == "human":
                chat_messages.append(
                    HumanMessage(content  = message['content'])
                    
                )
                
            elif message['role'] == "ai":
                chat_messages.append(
                    AIMessage(content = message['content'])
                )
                
        return chat_messages
    
    
    def add_messages(self, messages):
        for message in messages:
            if isinstance(message, HumanMessage):
                role = "human"
            
            elif isinstance(message, AIMessage):
                role = "ai"
                
            else:
                continue
            
            save_message(supabase = self.supabase, conversation_id = self.conversation_id, role = role, content = message.content)
            
    def clear(self):
        (self.supabase.table("chat_messages").delete()
        .eq("conversation_id", self.conversation_id).execute())
            
        