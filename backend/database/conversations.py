from datetime import datetime, timezone

def create_conversation(supabase, session_id, pdf_id):
    
    #no exist, if exist update last_active
    (supabase.table("sessions"
                    ).upsert(
                        {
                            "session_id": session_id,
                            "last_active": datetime.now(timezone.utc).isoformat()
                        },
                        on_conflict = "session_id"
                    )
                    .execute())
    
    result = supabase.table("conversations").upsert(
        {
            "session_id": session_id,
            "pdf_id": pdf_id
        },
        on_conflict = "session_id,pdf_id"
    ).select("conversation_id").execute();
    
    
    data =  result.data
    
    if not data:
        raise Exception("Could not create or retrieve conversation")
    
    return data[0]['conversation_id']
