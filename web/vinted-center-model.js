(function(root){
  'use strict';
  const sections={
    'Połączenie':['session_status','whoami'],
    'Marketplace':['search','search_filters','suggest','list_categories','suggest_category','find_brand','find_city','listing_options','get_item','similar_items','get_seller','seller_items','list_favorites','list_saved_searches','set_favorite','toggle_follow','save_search'],
    'Garderoba':['my_items','item_stats','list_item_likers','pause_item','reserve_item','delete_item'],
    'Zakupy i sprzedaż':['list_purchases','list_sales','get_transaction'],
    'Inbox i oferty':['list_inbox','get_conversation','get_offer_status','unread_count','list_notifications','get_offer_constraints','send_message','send_offer','respond_offer','counter_offer','offer_to_liker','mark_conversation_read','delete_message','delete_conversation'],
    'Listing Studio':['publish_item','publish_draft','update_draft','edit_item','delete_draft'],
    'Konto i portfel':['wallet','update_profile','block_user','set_holiday_mode','set_bundle_discounts'],
    'Automation Lab':['message_all_likers','listing_from_photos','negotiate_offer','relist_item'],
    'Checkout':['pickup_points','checkout_prepare','checkout_pay','checkout_status']
  };
  function initial(){return {health:'unknown',blocked:false,lastSuccess:null,queued:0,log:[]};}
  function simulate(state,event,now){
    const s={...state,log:[...state.log]};
    function note(message){s.log.unshift({at:now,message});s.log=s.log.slice(0,12);}
    if(event==='reset')return initial();
    if(!['success','401','403','429','partial'].includes(event))throw Error('unknown fixture');
    if(s.blocked){s.queued=1;note('Zadanie oczekuje; wspólna blokada dostępu. Brak kolejnego żądania.');return s;}
    if(event==='success'){s.health='healthy';s.lastSuccess=now;s.queued=0;note('Kompletny snapshot testowy przyjęty do staging.');}
    if(event==='401'){s.health='auth_required';s.blocked=true;s.queued=1;note('HTTP 401: wymagane poprawne uwierzytelnienie. Nie ponawiamy.');}
    if(event==='403'){s.health='access_denied';s.blocked=true;s.queued=1;note('HTTP 403: zatrzymano odczyty. Ostatni poprawny snapshot pozostaje.');}
    if(event==='429'){s.health='rate_limited';s.blocked=true;s.queued=1;note('HTTP 429: wspólny cooldown; zadanie pozostaje w kolejce.');}
    if(event==='partial'){s.health='invalid_response';s.queued=0;note('Niepełny snapshot odrzucony. Bez publikacji.');}
    return s;
  }
  function selected(manifest,section,query='',kind='all'){
    const q=query.toLowerCase().trim();const names=sections[section];
    return manifest.capabilities.filter(c=>(!names||names.includes(c.name))&&(kind==='all'||c.kind===kind)&&`${c.name} ${c.signature}`.toLowerCase().includes(q));
  }
  const model={sections,initial,simulate,selected};
  if(typeof module!=='undefined'&&module.exports)module.exports=model;else root.VG2Model=model;
})(globalThis);
