"""One exact original CF-rejected complex scene may receive a native candidate.
User-authorized closed chapter298 class fallback; never a model/provider retry,
never a blanket approval, and never modifies the V2 pilot rule.
"""
import copy,os,re
from hosted_story_art import ArtError
from hosted_visual_worker import canonical,digest
from hosted_cf_298_epoch import VERSION,MODE as EPOCH_MODE,legacy_digest
from hosted_cf_forward_chain import _prior_epoch,_settled
from hosted_gpu_hold import gpu_hold
import hosted_cloudflare_image as cf
from hosted_cf_failed_v2_proof import failed_v2_proof,exact_review

MODE='cf_original_complex_native_fallback_v1'
FLAG='MOUNT_HUA_NATIVE_COMPLEX_FALLBACK_ENABLED'
REMAINING_FLAG='MOUNT_HUA_NATIVE_REMAINING_298_ENABLED'
# Explicit owner-authorized chapter298-only remaining original reject scope.
REMAINING_TARGETS={
    'scene-004':{'candidate': 'e0101cb6e2dbef8b775d3bb0c7a9acbabf845cc25090fb1d3c2c63f5147152d4', 'image_sha256': '27ae7cb0e4e499c7970c668d7a869cb3014f5a3a3375b0296345ae67f672c848', 'spec_sha256': 'e72dd43f052d4c879829c26679424f388b8c7cbf0975ef23278a95153490a115', 'references': {'lee_song_baek': '0a6fc98c44737dbd21ffa3d99080e82db9126ab8293078575373aae857f26c25', 'chung_myung': '73ebe59fc629c66107297407c816dd785bede87d99d4fee1fb92014238b85bd5'}},
    'scene-008':{'candidate': '2b228297c7b718eb12d79f2b68a0e461bdd9d8048b3165ba798d305656fcd535', 'image_sha256': '2e915cb722cf44f728168e21e43c6add9fd596d5d38e8a4940ffea0428e388a3', 'spec_sha256': '43a05777079584bc3819ee5fd920ce074c372a62d06529af9e66495fe28691cf', 'references': {'lee_song_baek': '0a6fc98c44737dbd21ffa3d99080e82db9126ab8293078575373aae857f26c25', 'chung_myung': '73ebe59fc629c66107297407c816dd785bede87d99d4fee1fb92014238b85bd5'}},
    'scene-009':{'candidate': 'e721ede7b2d378cd133a275ae5ebe410d04b56404a6913216cad73ca29ac2ce0', 'image_sha256': '27aa68d9956ded0a7f56961c46600ff3131578ee9e42293e883a7e3794196e19', 'spec_sha256': 'a27e3cae3b6aa8d8ea761d578dbb349a65bb94ea8d5c2db5bd15d8debd8a280b', 'references': {'chung_myung': '73ebe59fc629c66107297407c816dd785bede87d99d4fee1fb92014238b85bd5', 'lee_song_baek': '0a6fc98c44737dbd21ffa3d99080e82db9126ab8293078575373aae857f26c25'}},
    'scene-011':{'candidate': 'c825568d40446dd2c4a57692dd2db43f45fc9480539ee1627bb4a6da38294a96', 'image_sha256': '0a02138701a9ffcf6d06306565d0787b9939d3dff8d1b81a7afcb84df2843d7f', 'spec_sha256': 'a69cf64329e34b0b72873a19d58265b80d1ba005f00ba9ae55c7818462c5cf0c', 'references': {'chung_myung': '73ebe59fc629c66107297407c816dd785bede87d99d4fee1fb92014238b85bd5', 'lee_song_baek': '0a6fc98c44737dbd21ffa3d99080e82db9126ab8293078575373aae857f26c25'}},
    'scene-012':{'candidate': 'c6e5f57a6586b8ca4d9548d4fcb2f4ca8c99eff4a9901f28976dd1b118307ff3', 'image_sha256': '6024287699093f54da9d790b939d2f0266c159388d350869a92bc66b34b6a0df', 'spec_sha256': 'd62a7a6bc78362fc730a5bbfc7ae0787ed923bca8bb497fb53a2f828e9b8bb47', 'references': {'chung_myung': '73ebe59fc629c66107297407c816dd785bede87d99d4fee1fb92014238b85bd5'}},
    'scene-013':{'candidate': '19e1b6f8b8767f3994dbe8b8abb7a0b8433ea2e4adc59ffec16a556878de201c', 'image_sha256': '70d97b707fae7abbd80d13c8e90fcaed0b3876e410d8a67c27c2b0f221662e02', 'spec_sha256': '3d3d4a0c4a0f71c57f2ee3c28170af6560591f4d6932a5f7514949d49d968e9f', 'references': {'lee_song_baek': '0a6fc98c44737dbd21ffa3d99080e82db9126ab8293078575373aae857f26c25'}},
    'scene-014':{'candidate': '76e62353a3506011bf14f1544542cac993152a0959ea53971807be1a5b69fab3', 'image_sha256': '177ca2e6c89d01c3a97c3b357172c3dabccf7add0000226f4028456a7b743f1b', 'spec_sha256': '077f40fca26a519663df450d32ff0d851800d0f28a86f4aa7771df252500774d', 'references': {'chung_myung': '73ebe59fc629c66107297407c816dd785bede87d99d4fee1fb92014238b85bd5', 'lee_song_baek': '0a6fc98c44737dbd21ffa3d99080e82db9126ab8293078575373aae857f26c25'}},
    'scene-022':{'candidate': '3dd2bbce5ed07af761c14bf18fa3060a0db5c852355c8500c2ac6cc34da452c2', 'image_sha256': 'f2a5be5c8dcc3a47805a85f88bd439282f1a24d2d8964ae48708b3d8f106ecb3', 'spec_sha256': 'c3f5832ffd1367ba488b0916a73e7ca5b84a0e78a7fec6e907bdce2f9ccb7bec', 'references': {'baek_cheon': 'd14567ca80c6005bd9b3651849a60e626bd1cf556df6a14c93fc8fd6e0091530'}},
    'scene-024':{'candidate': 'f8e737514dd3a19427d64c38f69300c60e4b25df7f60ff390416fc7b6e295ee1', 'image_sha256': '10df6f913c61ab9d5575c94ffb94ca21f7d8d382082776525270a7c09b184c87', 'spec_sha256': '7634c2420ab8f182c55f48deb3d7e57c6493714fcf9f0e1ee09a77662a07ce81', 'references': {'baek_cheon': 'd14567ca80c6005bd9b3651849a60e626bd1cf556df6a14c93fc8fd6e0091530'}},
    'scene-027':{'candidate': '94629197e9811c1e05a5336aeab03e555044e081c8202080a02f42dd2f7f00be', 'image_sha256': '04d12836b334ca4ab3e30a4b67c9468ceba547a881afb656320964ba0d711afa', 'spec_sha256': '5a424404d3ec1adcdfa1baf032d7c523c4d45a0fac86f8a7860e86d7fdb7424d', 'references': {'lee_song_baek': '0a6fc98c44737dbd21ffa3d99080e82db9126ab8293078575373aae857f26c25'}},
    'scene-029':{'candidate': '39f8243555df0a8f1288b124605aeb1ddb75ae6fc1be46002fb38479cda131fa', 'image_sha256': '1f278061c1d2dd668da0c8a55ac0efa258b5c7b1b765e9e53d9a0024f5031045', 'spec_sha256': '5edb5bbe7bd28d670cccb5be03b7c66008f103432a646e7812bb9b9eb18b63c1', 'references': {'lee_song_baek': '0a6fc98c44737dbd21ffa3d99080e82db9126ab8293078575373aae857f26c25'}},
    'scene-031':{'candidate': '3a4ad8d93066989fd1d0bd8323cbf40a7dcb0b910b4bfc9b66aa56da98118887', 'image_sha256': '2450c384fa33ad743bc225267ae1ab1d621484d0734792d2a371b82c993d54a8', 'spec_sha256': '9ccbcd98234e8faa3f4bf1587debe2abe9b1abd4c81903a17ca0e00beee8d75e', 'references': {'chung_myung': '73ebe59fc629c66107297407c816dd785bede87d99d4fee1fb92014238b85bd5'}},
}
REFS={'lee_song_baek':'0a6fc98c44737dbd21ffa3d99080e82db9126ab8293078575373aae857f26c25','chung_myung':'73ebe59fc629c66107297407c816dd785bede87d99d4fee1fb92014238b85bd5'}
# Closed immutable exact reviewed original rejects; populate only from
# independently reviewed source/QA candidate hashes. No rule based on cast size.
TARGETS={
    'scene-015':{'candidate': 'b7162c92dbef14f15d3cb8129e122e77fb114437eccd15f1a3fc4506009251cd', 'image_sha256': 'ef8ea869c093ce743c13014db0687af83c8760e919c78b864b893233e4d8065f', 'spec_sha256': 'dd8ee74d561a79a098574cd1dfdc5a8e1e1e4b78c50997f6e70823f1f10f5c51'},
    'scene-016':{'candidate': '648b35d373465507a939f96d9a80eede6da8a2dedc88b7b00a603ccfcec8ba8a', 'image_sha256': '12ff32bd917942a5047a2a0f89970004041d253bb1704a71d4c51ddfb3f86f73', 'spec_sha256': '4656a33c701192c5389c2bf45d04fb8fc67cf2e3ac824d10c7486a2f2b11535c'},
    'scene-017':{'candidate': 'ae3e22d972bba14e7812e7b9e305248a3a49f65cf3545c99b2fc671d5d9e7534', 'image_sha256': '6fb93a16eec875723b73e061fba2950cb52f01c1c74ff57d90547b6f344b128f', 'spec_sha256': '2aafb261c71f815f77ca81f1a93f7ff6d900f9a84504bf269d452649993efb45'},
    'scene-018':{'candidate': '34732cc285916d2c62c8523fddeede6d585c2b90206c90563e6a09a22e660450', 'image_sha256': '76001b80d1a7326091c82a8750826f9655936e859f977fefff606c391db4aa5a', 'spec_sha256': 'dd8e5fd104592b5e9459ac5c0a88cd2418cce700bca2c63e02def434650b7d30'},
    'scene-019':{'candidate': 'c43aff19d9d17698a6a2db96389f1cfbb339e1b45a438509022c65fc2c4787e7', 'image_sha256': '6183a8cfe265da1a16978ab3db788a51f7f62663c0e17486384173d8c4a66e2b', 'spec_sha256': '25ee7ea8491aa5e1db687a35c65911490ad6c6576d3e5a8d924f13a3652c99cf'},
    'scene-021':{'candidate': '95d8c08b2bf35e11f62a83922b1217c69ebe29187c52ae187cf83dee38fd8ad7', 'image_sha256': 'e7366c3697dbcfa89ca7ca6c23b6effa05d02ffbc4b31967b6fc4e4b31bd008a', 'spec_sha256': '5989a774974eae26247fca4d89201b8241ac027483b420c3d45b023727482304'},
    'scene-023':{'candidate': '1c330cc8b99021f7fd22e98bebc55ad467761a59d64d76208dae2aeed5da53d5', 'image_sha256': 'e4f04c2a4ac00229393ea0429609f666157b7d1d5f7b9be4f4ec7acf1268764b', 'spec_sha256': '87a88cbebd05a25ce53ecf83ea95fe3818e1b25830c9c049b13c7ede66ba3c48'},
    'scene-026':{'candidate': '236059126c5bc4de445aafa4a4c7e093fb1e46141639a05737d89825a5141c66', 'image_sha256': '6ca2f21329dd6e2dc965d785e185a713a9f1331965060c45da5ee6ece0c9b618', 'spec_sha256': 'cb80d2d6f9f3851707326f0aefa224b76424c7bf38e9d0061d958a71fb557451'},
    'scene-028':{'candidate': '54da0097d91ddf585dadd49c461b7d8ca0247a4632f71978cf9a42e43ba0d495', 'image_sha256': '0045e7eb61b8e8d1c01dd18e35252609947d57e0fc8e25576fd6d9f12aa66bca', 'spec_sha256': 'a8660e4bea35f623728bf0366d83dd05c11bd284c4b476331154e26f1d81c6f7'},
    'scene-032':{'candidate': '5c66ca8330a91f4d9e2e91e33b6fe9b4130429f54335c1162d383d4caa25d8e4', 'image_sha256': '5fcab0154d472decab7db7d2edb77ed9dabb6544ce6df6c556fe313a9c604222', 'spec_sha256': '97da3515ce7bd0042f555e5b7a7b3898f18fc170a390c7acd279f71d6ce93ec9'},
    'scene-033':{'candidate': '6a693342cf674a764e427c2a080875998d1b73cb48dc14d57c61951e4d6299dd', 'image_sha256': '936ba43a86ef230c1aa4e2cecd33a1cdb18bc659e18eea75b04c52226952b3fb', 'spec_sha256': '69f0fa47e114a2e365226e046498b34353d1bc832d86ea9d0918e5830710dff6'},
    'scene-034':{'candidate': 'd7c5af9dc9d253dd68498c5b4d97e767492fbb92d788dd41e6417684bfbd9496', 'image_sha256': 'e7fd4063872061482abca235802483380c673cc7b9462560381991455acdf642', 'spec_sha256': 'a4b8d24e454b076c5a8b36c14536ca2d6c1791f28499650c0eeb8f95ed94ff23'},
    'scene-035':{'candidate': '0a5858256a867045d4cc6027e02633f44de238d65e4cea3b5e541038daa1c36f', 'image_sha256': '1b3adeafb3ffd6b52579efd5d307eac906e0073917893ea2e870ea47b185b3aa', 'spec_sha256': 'e53ae78dbb21be1fc303edef9aac78698d813f09a20024ebbb4cad460e082847'},
    'scene-036':{'candidate': '132b9dc91b55f632ec136a8be29d574d55814704426c5a4535f13ad792784d2f', 'image_sha256': 'd816db04db29ee805d3eab4d3d63a791fce2453a3fc1eb9c3c0b19728f765cfc', 'spec_sha256': '860735af878e105f6a8cafbac4190c3de25c264dc78bb136f0c72fd87a0789d8'},
    'scene-037':{'candidate': '3d1d4de2311e3dc4045e5bbd10daae6239106b296e67065846b56415bbafd2dc', 'image_sha256': 'cf290e95028746b1b9546aefaa0b5c7dca7a375075bce5b29e01528613155c5a', 'spec_sha256': 'fa8e1531d546b66c3b246f8b0abbbacc3a008bc2e3b8a82d76f93bb998d7b966'},
    'scene-038':{'candidate': 'fd30a9ec06c4ebabe6235f34c695343ae79c8cbb7d1d50f093528e6530d2d9e2', 'image_sha256': '814680bebd4d89c2c896726cb45178c76dac969dd7c686490a84a8171f4c217a', 'spec_sha256': 'e07d61cc8dbe3677d013da95fae463f100386d8a945bd4ba4353ffedf90e08ff'},
    'scene-039':{'candidate': '76ed188503bec47209fb47c961006f69150612d18195359b83da76352454198b', 'image_sha256': 'e9c7dc68034ef50c202e7c4d52f25ac4c801155599031e461da57ac9c7c20a44', 'spec_sha256': 'c01d9bc54cd241cf227eb5886a869c28f300c85379bfe639caff10bdbf342ad3'},
    'scene-040':{'candidate': 'c14a7f6e4eb395017b711f22ef732ef2324ef4f0f607e8619fe7339161604c95', 'image_sha256': '203acb78c0aa6f39dc1ff31a39ee09ebd29f3352d0621199dce085b7ca5d53da', 'spec_sha256': '406cfe5e6a0a4825e8528bd50ae2cac177d63f1b046c5aa24ac1310f1b2085c0'},
    'scene-041':{'candidate': '9194e661af1ac2b3f396914970ac570fa24adfa0354a552aaff09c44a1a5b4cc', 'image_sha256': 'b5b25a5dc0a13e4fd834353925cae9852bddcfc2677e24550756cdf0403a4809', 'spec_sha256': 'e740ee5deea1224b1bf882d0ba1d5cda54e5dd3dc69d6e6154be958b55708bd0'},
}

def target_for(scene):
    return TARGETS.get(scene) or REMAINING_TARGETS.get(scene)

def target_refs(scene):
    return REFS if scene in TARGETS else REMAINING_TARGETS.get(scene,{}).get('references')

def eligible_target(ch,scene):
    return ch==298 and ((os.getenv(FLAG)=='1' and scene in TARGETS) or (os.getenv(REMAINING_FLAG)=='1' and scene in REMAINING_TARGETS))

def proof(doc,ch,v,row,scene,*,specs=None,w=None,info=None,queued=False,_batch_members=None,_verified_v2_proof=None):
    """Validate actual old V2 failures and exact untouched selected original.
    At admission, authenticate source spec/ref/hash and read actual encrypted
    V2 pilot images. Subsequent staged upload only checks immutable proof.
    """
    from hosted_visual_qa import scene_fingerprint,CHECKS
    try:
        if not eligible_target(ch,scene) or v!=VERSION or not isinstance(row,dict) or row.get('chapter')!=ch or row.get('version')!=v:return None
        # A prior class-native candidate must receive an actual exact fresh
        # review before another class scene is admitted. Never infer approval.
        # A recorded reject may remain held for later independent operator
        # action; publication still requires six-check approvals for all.
        for other,hist in row.get('qa_rejected_history',{}).items():
            if other==scene or _batch_members is not None and other in _batch_members or not any(h.get('manual_queue',{}).get('mode') in (MODE,'cf_complex_native_intake_batch_v1') for h in hist):continue
            rec=row.get('candidate_repairs',{}).get(other,{})
            qr=row.get('qa_scene_receipts',{}).get(other,{})
            if rec.get('attempt')!=1 or qr.get('decision') not in ('approve','reject') or not exact_review(row,other,qr,scene_fingerprint(row,other),qr['decision']):return None
        # In the newly approved scope, never start a wave while a corrective-
        # first native sibling awaits its exact current QA receipt.
        if scene in REMAINING_TARGETS:
            for other,hist in row.get('qa_rejected_history',{}).items():
                if not any(h.get('manual_queue',{}).get('mode')=='cf_rejected_quality_native_fallback_v1' for h in hist):continue
                rec=row.get('candidate_repairs',{}).get(other,{})
                qr=row.get('qa_scene_receipts',{}).get(other,{})
                if rec.get('attempt')!=2 or qr.get('decision') not in ('approve','reject') or not exact_review(row,other,qr,scene_fingerprint(row,other),qr['decision']):return None
        target=target_for(scene);refs=target_refs(scene);u=doc['cloudflare_image_usage'];e=_prior_epoch(u)
        if not e or e.get('mode')!=EPOCH_MODE or e.get('chapter')!=ch or e.get('version')!=v or e.get('state')!='complete' or e.get('hold') or e.get('legacy_sha256')!=legacy_digest(u,e['day']) or not _settled(u,e['day']) or not cf.idle(doc) or any(row.get(k)!=e.get(k) for k in ('job','art_revision','cue_hash')) or row.get('candidate_plan_hash')!=e.get('plan_hash') or row.get('done')!=row.get('total') or row.get('total')!=e.get('total') or row.get('qa_publish_claim') or row.get('claim'):return None
        pos=next(i for i,x in enumerate(row['scenes']) if x['id']==scene);original=row['candidate_batches'][pos]
        if row.get('candidate_repairs',{}).get(scene) or original.get('repair_attempt')!=0 or original.get('start')!=pos or original.get('end')!=pos+1 or original.get('plan_hash')!=e['plan_hash']:return None
        history=row.get('qa_rejected_history',{}).get(scene,[])
        if queued:
            if len(history)!=1 or history[0].get('candidate')!=original:return None
            review=history[0].get('review',{})
        else:
            if history:return None
            review=row.get('qa_scene_receipts',{}).get(scene,{})
        shadow=copy.deepcopy(row)
        if queued:
            shadow.get('repair_pending',{}).pop(scene,None)
            if shadow.get('candidate_upload',{}).get('scene')==scene:shadow.pop('candidate_upload')
        fp=scene_fingerprint(shadow,scene)
        checks=review.get('checks',[])
        if not exact_review(row,scene,review,fp,'reject') or fp!=target['candidate'] or review.get('image_sha256')!=target['image_sha256'] or not ({'action','anatomy','source_alignment','continuity','identity'}-set(checks)):return None
        matches=[a for a in u.get('attempts',{}).values() if a.get('epoch')==e['id'] and a.get('scene')==scene]
        if len(matches)!=1:return None
        a=matches[0]
        if a.get('status')!='complete' or a.get('day')!=e['day'] or a.get('chapter')!=ch or a.get('version')!=v or a.get('art_revision')!=e['art_revision'] or a.get('model')!=cf.MODEL or a.get('repair_attempt',0)!=0 or original.get('origin',{}).get('provider')!='Cloudflare Workers AI' or original['origin'].get('model')!=cf.MODEL or original['origin'].get('generation_id')!='client-'+a['run'] or original.get('original_png_sha256')!=a.get('provider_media',{}).get('converted_png_sha256'):return None
        if {p['id']:p['original'] for p in a.get('references',[])}!=refs or any(p.get('original')!=refs.get(p.get('id')) for p in a.get('references',[])):return None
        if specs is not None:
            spec=specs[pos]
            if digest(canonical(spec))!=target['spec_sha256'] or {x['id'] for x in spec['characters']}!=set(refs) or info is None or info.get('registry_sha256')!=e['registry_sha256'] or info['identity']['references']!=refs or w is None:return None
            old_v2=failed_v2_proof(doc,e,row,specs,w,read_images=_verified_v2_proof is None)
            if _verified_v2_proof is not None and old_v2!=_verified_v2_proof:return None
        else:
            # The original source and encrypted sample bytes were verified
            # during admission. All exact immutable identities rechecked.
            old_v2=failed_v2_proof(doc,e,row,row['scenes'],None,read_images=False)
        if not old_v2:return None
        return {'mode':MODE,'epoch':e['id'],'job':row['job'],'art_revision':row['art_revision'],'cue_hash':row['cue_hash'],'plan_hash':e['plan_hash'],'registry_sha256':e['registry_sha256'],'target':copy.deepcopy(target),'original_provider_receipt_sha256':digest(canonical(a)),'original_candidate_receipt_sha256':digest(canonical(original)),'original_review_sha256':digest(canonical(review)),'failed_v2_proof':old_v2,'reference_hashes':copy.deepcopy(refs)}
    except (ArtError,KeyError,ValueError,TypeError,AttributeError,StopIteration,IndexError):return None

def allowed(doc,ch,v,row,scene,run=None):
    if run is not None:return False
    stage=doc.get('forward_plan_stage') or {}
    if stage.get('kind')!=MODE or stage.get('chapter')!=ch or stage.get('version')!=v or stage.get('scene')!=scene or stage.get('attempt')!=1 or row.get('state')!='queued' or row.get('phase')!='waiting_approved_worker' or row.get('repair_pending')!={scene:1}:return False
    try:
        if gpu_hold(doc)!=stage.get('preserved_gpu_hold'):return False
        for r in doc.get('art_jobs',{}).values():
            if r.get('job')==row.get('job'):continue
            if r.get('state')=='running' or r.get('candidate_upload') or r.get('repair_pending') or r.get('qa_publish_claim') and r.get('state')!='complete':return False
        h=row['qa_rejected_history'][scene];last=h[-1];queue=last.get('manual_queue',{})
        return bool(proof(doc,ch,v,row,scene,queued=True)==stage.get('cf_proof') and queue.get('mode')==MODE and queue.get('scene')==scene and queue.get('attempt')==1 and digest(canonical(queue))==stage.get('queue_sha256') and stage.get('reference_hashes')==target_refs(scene)==queue.get('reference_hashes') and queue.get('review_sha256')==digest(canonical(last['review'])) and last['review'].get('decision')=='reject' and last['review'].get('image_sha256')==queue.get('image_sha256') and not row.get('qa_scene_receipts',{}).get(scene) and (not row.get('candidate_upload') or row['candidate_upload'].get('scene')==scene and row['candidate_upload'].get('repair')==1))
    except (ArtError,KeyError,ValueError,TypeError,AttributeError,IndexError):return False
