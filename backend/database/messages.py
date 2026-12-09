#fetch messages for a particular session
def get_messages(supabase, conversation_id):
    results = (
        supabase.table("chat_messages")
        .select("role, content, created_at")
        .eq("conversation_id", conversation_id)
        .execute()
    )
    
    if results and results.data:
        return results.data

    return []


#push message
def save_message(supabase, conversation_id, role, content):
    result = (
        supabase.table("chat_messages")
        .insert(
            {
                "conversation_id": conversation_id,
                "role": role,
                "content": content
            }
        )
        .execute()
    )
    
    return result.data