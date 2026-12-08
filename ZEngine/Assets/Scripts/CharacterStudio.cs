using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using ZEngine;
using ZEngine.UIElements;

public partial class CharacterStudio : MonoBehaviour
{
    CharacterDynamics dynamics = null!;
    PoseFolds folds = null!;
    Stockings stockings = null!;
    SkinPress skinPress = null!;
    CharacterShapes shapes = null!;
    ShapeRenderer shapeRenderer = null!;
    // One dye per garment, then the dyes of the character itself.
    static readonly string[] bodyDyes = { "skin", "eyes", "brows", "nails", "hairColor", "kaguneColor", "underwearColor", "stockingColor",
        SecondTop, SecondShorts, SecondUnderwear };
    string[] dyeNames = Array.Empty<string>();
    Color[] dyes = Array.Empty<Color>();
    Color Dye(string name) => dyes[Array.IndexOf(dyeNames,name)];
    // Hair, underwear and stocking textures hold a neutral shade, so these dyes are the colours themselves.
    static int DefaultRgb(string name) => name=="hairColor" ? 0x693C28 : name=="kaguneColor" ? 0xD81628
        : name=="underwearColor" ? 0xA85666 : name=="stockingColor" ? 0x1E191D
        : name==SecondTop ? 0x2C4670 : name==SecondShorts ? 0x2A2C34 : 0xFFFFFF;
    static Color FromRgb(int rgb) => new Color32((byte)(rgb>>16),(byte)(rgb>>8),(byte)rgb,255);
    ColorField[] swatches = Array.Empty<ColorField>();
    readonly string[] clips = { "Idle", "Walk", "Squat", "Jump", "Sprint", "Wave", "Grip", "HeadTurn", "Bidiba", "Booging", "CryForMe", "Entranced", "HipsDontLie" };
    readonly string[] motions = { "Стойка", "Шаг", "Присед", "Прыжок", "Спринт", "Взмах рукой", "Поворот", "Повороты головы", "Bidiba", "Booging", "Cry For Me", "Entranced", "Hips Don't Lie" };
    // Indices of the garments of each switch; the position after the last one means "none".
    int[] topItems = Array.Empty<int>(), bottomItems = Array.Empty<int>();
    string[] tops = Array.Empty<string>(), bottoms = Array.Empty<string>();
    readonly string[] underwearOptions = { "Комплект", "Только трусы", "Без белья" };
    readonly string[] stockingOptions = { "Без чулок", "Чулки" };
    readonly string[] palettes = { "Оригинал", "Терракота", "Графит" };
    readonly string[] skinTones = { "Исходный", "Тёплый", "Тёмный" };
    readonly string[] views = { "Весь рост", "Лицо", "Одежда", "Ноги" };
    static readonly string[] tabNames = { "Образ", "Одежда", "Поза", "Эмоции" };
    // Presets offered next to each colour field. Hair, underwear and stockings take them as they are; the other
    // dyes multiply the colour of the model, so their presets are shades: warm, cool, rose, darker.
    static readonly int[] garmentPresets = { 0xFFC49C, 0xA8C4FF, 0xFFA8BC, 0x8C8C8C };
    static readonly int[] skinPresets = { 0xFFE6D6, 0xF2CBB0, 0xD9A98C };
    static readonly int[] hairPresets = { 0x1E1814, 0xD9B56A, 0x9A3B22, 0x9C9691, 0x45589A };
    static readonly int[] kagunePresets = { 0x8E0A1C, 0xA8146A, 0xFF3318, 0x3D46D8 };
    static readonly int[] underwearPresets = { 0xEFE9E2, 0x242428, 0x34466E, 0x7C9A86 };
    static readonly int[] stockingPresets = { 0x4A4046, 0xB98267, 0xF3EEEA, 0x8F1D30, 0x27335E };
    static readonly int[] eyePresets = { 0x7FB2FF, 0x8FD39A, 0xD6A56A, 0x8C8C8C };
    static readonly int[] nailPresets = { 0xFF8C96, 0xC0405C, 0x7A6AA8, 0x505058 };
    // The width taken by the inspector on the left, in interface units.
    const float InspectorWidth = 404;
    const float ReferenceWidth = 1280, ReferenceHeight = 720;
    ChoiceGroup tabs = null!, toneChoice = null!, hairChoice = null!,
        topChoice = null!, bottomChoice = null!, underwearChoice = null!, paletteChoice = null!, viewChoice = null!,
        stockingChoice = null!;
    Button mendButton = null!;
    VisualElement stockingTools = null!;
    Label hintText = null!;
    // 1 while the stockings are worn.
    int hosiery;
    bool pulling, pullTorn;
    GarmentSliders garmentSliders = null!;
    ConfirmButton confirmLoad = null!;
    VisualElement[] pages = Array.Empty<VisualElement>();
    VisualElement[] colorRows = Array.Empty<VisualElement>();
    (Button button,int rgb)[][] dyeButtons = Array.Empty<(Button,int)[]>();
    VisualElement hint = null!;
    Button loadButton = null!;
    Label dirtyLabel = null!;
    string savedLook = "";
    float zoom = 1, pan, lastPointerY;
    readonly Dictionary<string, Label> values = new();
    GameObject model = null!, rig = null!, cameraObject = null!;
    GameObject[] hairMeshes = Array.Empty<GameObject>();
    string[] hairLabels = Array.Empty<string>();
    int hairstyle;
    GameObject bra = null!, briefs = null!;
    int underwear;
    // Underwear is worn under the clothes and is drawn only where no garment covers it.
    bool BraShown => underwear==0 && top==topItems.Length;
    bool BriefsShown => underwear<2 && (bottom==bottomItems.Length || shapes.Garments[bottomItems[bottom]].showBriefs);
    GameObject[] garments = Array.Empty<GameObject>();
    readonly List<(SkinnedMeshRenderer renderer, int index, string original)> skin = new();
    bool draggingStand;
    float lastPointerX;
    Animator mainAnimator = null!;
    AudioSource motionAudio;
    VisualElement interfaceRoot = null!;
    Slider heightControl = null!;
    Button pauseButton = null!;
    int top, bottom, palette, tone, view, motion;
    float height = 1, angle = -14;
    // How far the breasts and the glutes follow their springs; the defaults are those of the former Blender setup.
    const float DefaultBreast = .64f, DefaultGlute = .57f;
    float softBreast = DefaultBreast, softGlute = DefaultGlute;
    Slider breastControl = null!, gluteControl = null!;
    // Metres per unit of the model at 100 %: the scale of "Character" in the scene. The model is one unit
    // tall, so this is also the standard height of the figure. `height` stays relative to it.
    float standard = 1;
    float Size => Height*Standard;
    bool paused;
    const string Pref = "character-studio.v1.";
    void Start()
    {
        model = GameObject.Find("Character")!;
        standard = model.transform.localScale.y;
        rig = model.transform.Find("Rig")!.gameObject;
        bra = rig.transform.Find("Underwear_Bra")!.gameObject;
        briefs = rig.transform.Find("Underwear_Briefs")!.gameObject;
        mainAnimator = model.GetComponent<Animator>()!;
        motionAudio = GetComponent<AudioSource>();
        cameraObject = GameObject.Find("Main Camera")!;
        shapes = new CharacterShapes(Path.Combine(Application.dataPath,"Character"));
        var wardrobe = shapes.Garments;
        garments = wardrobe.Select(g => rig.transform.Find(g.id)!.gameObject).ToArray();
        topItems = Enumerable.Range(0,wardrobe.Length).Where(i => !wardrobe[i].Bottom).ToArray();
        bottomItems = Enumerable.Range(0,wardrobe.Length).Where(i => wardrobe[i].Bottom).ToArray();
        tops = topItems.Select(i => wardrobe[i].label).Append("Без верха").ToArray();
        bottoms = bottomItems.Select(i => wardrobe[i].label).Append("Без низа").ToArray();
        dyeNames = wardrobe.Select(g => g.dye).Concat(bodyDyes).ToArray();
        dyes = new Color[dyeNames.Length];
        swatches = new ColorField[dyeNames.Length];
        hairMeshes = new GameObject[shapes.HairStyles.Count];
        hairLabels = new string[hairMeshes.Length + 1];
        for (int i = 0; i < hairMeshes.Length; i++)
        {
            var style = shapes.HairStyles[i];
            hairMeshes[i] = rig.transform.Find(style.Node)!.gameObject;
            hairLabels[i] = style.Label;
        }
        hairLabels[^1] = "Без волос";
        foreach(var renderer in rig.transform.Find("Body")!.gameObject.GetComponentsInChildren<SkinnedMeshRenderer>(true))
        {
            string original = renderer.material;
            int index = int.Parse(original.Substring(original.LastIndexOf("#mat",StringComparison.Ordinal)+4));
            skin.Add((renderer,index,original));
        }
        shapeRenderer = new ShapeRenderer(model.GetComponentsInChildren<SkinnedMeshRenderer>(true),shapes);
        dynamics = new CharacterDynamics(rig, garments, shapes);
        folds = new PoseFolds(rig, garments, shapes);
        stockings=new Stockings(Path.Combine(Application.dataPath,"Character"),rig,shapes);
        // In the order of BraPiece and BriefsPiece. Heights are those of the model: the underband of the bra
        // presses more than its straps and cups, the waist of the briefs more than the leg openings.
        skinPress=new SkinPress(rig.transform.Find("Body")!.gameObject.GetComponentsInChildren<SkinnedMeshRenderer>(true),
            new[]{Underwear(bra,.7495f,.45f,1f),Underwear(briefs,.598f,1f,.7f,parting:.024f)},stockings.Squeeze);
        gameObject.AddComponent<LateStep>().Step=()=>{ApplyCustomPose();folds.Tick();TickCompanionLook();dynamics.Tick();FollowStockings();FollowFigure();FollowKagune();TickFace();};
        var root = GetComponent<UIDocument>()!.rootVisualElement!;
        foreach (string key in new[]{"motion","height","status"})
            values[key] = root.Q<Label>(key)!;
        void Hook(string id, Action action) { root.Q<Button>(id)!.clicked += action; }
        hint=root.Q<VisualElement>("hintbar")!;
        dirtyLabel=root.Q<Label>("dirty")!;
        loadButton=root.Q<Button>("load")!;
        colorRows=new VisualElement[dyeNames.Length];
        dyeButtons=new (Button,int)[dyeNames.Length][];
        for(int i=0;i<dyeNames.Length;i++) dyes[i]=FromRgb(DefaultRgb(dyeNames[i]));
        for(int i=0;i<wardrobe.Length;i++)
            AddColorRow(root,wardrobe[i].Bottom?"bottomColors":"topColors",i,"Оттенок",garmentPresets);
        void BodyColor(string container,string dye,string caption,int[] presets) =>
            AddColorRow(root,container,Array.IndexOf(dyeNames,dye),caption,presets);
        BodyColor("underwearColors","underwearColor","Цвет",underwearPresets);
        BodyColor("stockingColors","stockingColor","Цвет",stockingPresets);
        BodyColor("skinColors","skin","Оттенок",skinPresets);
        BodyColor("hairColors","hairColor","Цвет",hairPresets);
        BodyColor("kaguneColors","kaguneColor","Цвет",kagunePresets);
        BodyColor("detailColors","eyes","Глаза",eyePresets);
        // The brows are too dark for a preset to show.
        BodyColor("detailColors","brows","Брови",Array.Empty<int>());
        BodyColor("detailColors","nails","Ногти",nailPresets);
        ChoiceGroup Choice(string container,string[] options,Action<int> set,bool record=true,string label="") =>
            new(root,container,options,i=>{ set(i); Refresh(); if(record) CommitHistory(label:label); });
        garmentSliders=new GarmentSliders(root,shapes,Adjust);
        garmentSliders.Sync();
        toneChoice=Choice("toneChoices",skinTones,i=>tone=i,label:"Тон кожи");
        hairChoice=Choice("hairChoices",hairLabels,i=>hairstyle=i,label:"Причёска");
        topChoice=Choice("topChoices",tops,i=>top=i,label:"Верх");
        bottomChoice=Choice("bottomChoices",bottoms,i=>bottom=i,label:"Низ");
        underwearChoice=Choice("underwearChoices",underwearOptions,i=>{
            underwear=i;
            values["status"].text=i<2 && !BraShown && !BriefsShown ? "Бельё видно без верха и низа" : "";
        },label:"Бельё");
        paletteChoice=Choice("paletteChoices",palettes,i=>palette=i,label:"Палитра");
        stockingChoice=Choice("stockingChoices",stockingOptions,i=>{pulling=false;hosiery=i;},label:"Чулки");
        stockingTools=root.Q<VisualElement>("stockingTools")!;
        mendButton=root.Q<Button>("mend")!;
        hintText=root.Q<Label>("hint")!;
        Hook("mend",()=>{pulling=false;stockings.Mend();Refresh();values["status"].text="Чулки целые";CommitHistory(label:"Зашить чулки");});
        viewChoice=Choice("viewChoices",views,i=>{view=i;zoom=1;pan=0;},record:false);
        pages=new[]{"pageLook","pageWardrobe","pagePose","pageEmotions"}.Select(n=>root.Q<VisualElement>(n)!).ToArray();
        tabs=new ChoiceGroup(root,"tabs",tabNames,ShowTab);
        void Cycle(string id, string[] options, Func<int> get, Action<int> set)
        {
            void Step(int delta) { set((get()+options.Length+delta)%options.Length); Refresh(); }
            Hook(id+"Prev",()=>Step(-1)); Hook(id+"Next",()=>Step(1));
        }
        Cycle("motion",motions,()=>motion,i=>{
            motion=i;
            if(customPoseEnabled){
                customPoseEnabled=false;
                RestoreRigBase(ActivePoseRig);
                SyncPoseUi();
                CommitHistory(label:"Анимация");
            }
            Play();
        });
        // The empty room around the toolbar still turns the model.
        foreach(string bar in new[]{"viewbar","hintbar","companionBar"}) root.Q<VisualElement>(bar)!.pickingMode=PickingMode.Ignore;
        root.Q<VisualElement>("hintbar")!.Q<Label>()!.pickingMode=PickingMode.Ignore;
        root.Q<VisualElement>("companionBar")!.Q<Label>()!.pickingMode=PickingMode.Ignore;
        var surface=root.Q<VisualElement>("turntableSurface")!;
        surface.RegisterCallback<PointerDownEvent>(e=>{
            if(e.button!=0) return;
            lastPointerX=Input.mousePosition.x;
            lastPointerY=Input.mousePosition.y;
            // A press on a stocking takes hold of it, anywhere else turns the stand.
            if(hosiery==1 && !companionMode)
            {
                var ray=PointerRay();
                if(stockings.Grab(ray.origin,ray.direction)){pulling=true;pullTorn=false;return;}
            }
            draggingStand=true;
        });
        surface.RegisterCallback<WheelEvent>(e=>{
            if(!companionMode && e.delta.y!=0) Zoom(e.delta.y<0 ? 1.15f : 1/1.15f, e.position.y/InterfaceHeight());
        });
        pauseButton=root.Q<Button>("pause")!;
        Hook("pause",TogglePause);
        Hook("resetView",()=>{angle=-14;zoom=1;pan=0;Frame();});
        Hook("save",SaveActiveSlot);
        confirmLoad=new ConfirmButton(loadButton,"Заменить образ?",()=>studioInitialized && Look()!=savedLook,LoadActiveSlot);
        heightControl=root.Q<Slider>("heightSlider")!;
        heightControl.lowValue=.85f; heightControl.highValue=1.15f;
        heightControl.RegisterValueChangedCallback<float>(e=>{ChangeHeight(e.newValue); SetHeight(); Frame(); ShowSaveState(); CommitHistory("slider:height","Рост");});
        values["softBreastValue"]=root.Q<Label>("softBreastValue")!;
        values["softGluteValue"]=root.Q<Label>("softGluteValue")!;
        breastControl=root.Q<Slider>("softBreast")!;gluteControl=root.Q<Slider>("softGlute")!;
        breastControl.RegisterValueChangedCallback<float>(e=>{softBreast=e.newValue;SetSoftness();ShowSaveState();CommitHistory("slider:softBreast","Колыхание груди");});
        gluteControl.RegisterValueChangedCallback<float>(e=>{softGlute=e.newValue;SetSoftness();ShowSaveState();CommitHistory("slider:softGlute","Колыхание ягодиц");});
        interfaceRoot=root;
        SetUpFigures(root);
        SetUpShading(root);
        // After the shading and the body shapes, which collect the renderers of the model.
        SetUpKagune(root);
        shapeRenderer.ApplyAll();
        Play();
        SetUpPose(root);
        SetUpFace(root);
        Refresh(); ShowTab(0);
        SetUpHistoryAndSlots(root);
        ApplyQaOverrideIfRequested();
        SetUpCompanion(root);
    }
    void ShowTab(int index)
    {
        for(int i=0;i<pages.Length;i++) pages[i].style.display=i==index?DisplayStyle.Flex:DisplayStyle.None;
        tabs.Show(index);
    }
    void AddColorRow(VisualElement root,string container,int slot,string caption,int[] presets)
    {
        var row=new VisualElement();row.AddToClassList("colorRow");
        var label=new Label(caption);label.AddToClassList("caption");row.Add(label);
        var field=new ColorField{name="color_"+dyeNames[slot],label="Свой"};field.AddToClassList("custom");
        void Pick(int rgb)
        {
            dyes[slot]=FromRgb(rgb);
            field.SetValueWithoutNotify(dyes[slot]);
            Refresh();
            CommitHistory(label:"Цвет");
        }
        int original=DefaultRgb(dyeNames[slot]);
        dyeButtons[slot]=presets.Prepend(original).Select((rgb,i)=>{
            var button=new Button{name="dye_"+dyeNames[slot]+i,text=i==0?"Исх.":""};
            button.AddToClassList(i==0?"original":"dye");
            if(i>0) button.style.backgroundColor=FromRgb(rgb);
            button.clicked+=()=>Pick(rgb);
            row.Add(button);
            return (button,rgb);
        }).ToArray();
        field.SetValueWithoutNotify(dyes[slot]);
        field.RegisterValueChangedCallback<Color>(e=>{
            dyes[slot]=new Color(e.newValue.r,e.newValue.g,e.newValue.b,1);
            Refresh();
            CommitHistory("color:"+dyeNames[slot],"Цвет");
        });
        row.Add(field);
        root.Q<VisualElement>(container)!.Add(row);
        swatches[slot]=field;colorRows[slot]=row;
    }
    // A slider of the clothes has moved.
    void Adjust(string name,float value)
    {
        shapes.Edit(name,value);
        shapeRenderer.Apply(name);
        ShowSaveState();
        CommitHistory("garment:"+name,"Посадка");
    }
    static int Rgb(Color color) { Color32 c=color; return (c.r<<16)|(c.g<<8)|c.b; }
    // Everything that belongs to the look itself; the camera and motion do not count.
    string Look() => studioInitialized ? CaptureSnapshot().Signature() : "";
    void ShowSaveState()
    {
        if(!studioInitialized) return;
        dirtyLabel.text=Look()!=savedLook ? "Есть несохранённые изменения" : "";
        loadButton.SetEnabled(slotStore.HasSlot(activeSlot));
        deleteSlotButton.SetEnabled(slotStore.HasSlot(activeSlot));
        confirmLoad.Disarm();
    }
    // The garments worn, by their identifiers.
    string[] Outfit()
    {
        var items=new List<string>(2);
        if(bottom<bottomItems.Length)items.Add(garments[bottomItems[bottom]].name);
        if(top<topItems.Length)items.Add(garments[topItems[top]].name);
        return items.ToArray();
    }
    // The cel shaded look appends its shader to the reference: "...#mat3?shader=...".
    static int MaterialIndex(string material) =>
        int.Parse(material.Split('?')[0].Split("#mat")[^1]);
    // The underwear keys from "ClothFit." on follow the application's state rather than a body slider.
    void ShapeBriefs()
    {
        foreach(var r in briefs.GetComponentsInChildren<SkinnedMeshRenderer>(true))
        {
            void Set(string key,float weight){int i=r.GetBlendShapeIndex(key);if(i>=0)r.SetBlendShapeWeight(i,weight);}
            // Flatten the elastic under either the hem of a top or the waist of a skirt.
            bool underSkirt = bottom<bottomItems.Length && shapes.Garments[bottomItems[bottom]].showBriefs;
            Set("ClothFit.UnderTop",top<topItems.Length || underSkirt ? 1 : 0);
            Set("ClothFit.UnderSkirt",underSkirt ? 1 : 0);
        }
    }
    const int BraPiece=0, BriefsPiece=1;
    SkinPress.Cloth Underwear(GameObject piece,float border,float upper,float lower,float parting=0) => new()
    {
        Meshes=piece.GetComponentsInChildren<SkinnedMeshRenderer>(true),
        Band=r=>shapes.Materials[MaterialIndex(r.material)]=="Бельё • резинка",
        Border=border,Upper=upper,Lower=lower,Parting=parting,
    };
    // Only the underwear that is drawn presses the body. Flesh does not roll out where clothes lie over the
    // edge: under a top or a skirt at the waist of the briefs, under a skirt at their legs too.
    void PressUnderwear()
    {
        bool skirt=bottom<bottomItems.Length && shapes.Garments[bottomItems[bottom]].showBriefs;
        skinPress.Wear(BraPiece,BraShown);
        skinPress.Wear(BriefsPiece,BriefsShown,top<topItems.Length || skirt ? 0 : 1,skirt ? 0 : 1);
    }
    static readonly Dictionary<string, string> motionAudioClips = new()
    {
        ["Bidiba"] = "5483016a226495cbda1a3fd12e1d7561",
        ["Booging"] = "7f4f69bb5b9d8ebc31bed85fd3a988a8",
        ["CryForMe"] = "78017ed3036b96918d5574e39c279d14",
        ["Entranced"] = "13d4652a0a0d3208f53bc4cdeea901e5",
        ["HipsDontLie"] = "d278d83817acbed29c051e351af579e6",
    };
    void OnDestroy() { DisposeCompanion(); motionAudio?.Stop(); dynamics?.Dispose(); }
    bool MotionHasAudio => motionAudioClips.ContainsKey(clips[motion]);
    void ApplyAudioMute()
    {
        if (motionAudio != null) motionAudio.mute = paused || (companionMode && companionMuted);
    }
    void SyncMotionAudio()
    {
        if (motionAudio == null) return;
        motionAudio.Stop();
        motionAudio.pitch = 1f;
        ApplyAudioMute();
        if (!paused && motionAudioClips.TryGetValue(clips[motion], out string clipGuid))
        {
            if (motionAudio.clip != clipGuid) motionAudio.clip = clipGuid;
            motionAudio.Play();
        }
    }
    // ZEngine AudioSource has no Pause/UnPause API; pitch = 0 holds the sample cursor in place (step = 0),
    // and mute = true silences the held sample with a smooth ramp so resume continues from the exact point.
    void UpdateMotionAudioPause()
    {
        if (motionAudio == null) return;
        if (!MotionHasAudio) { motionAudio.Stop(); return; }
        if (paused)
        {
            if (motionAudio.isPlaying)
            {
                motionAudio.pitch = 0f;
                motionAudio.mute = true;
            }
        }
        else
        {
            motionAudio.pitch = 1f;
            ApplyAudioMute();
            if (!motionAudio.isPlaying) SyncMotionAudio();
        }
    }
    void Play(float at=0)
    {
        if(customPoseEnabled) { EnterPoseBase(); return; }
        dynamics.Reset(); animator.Play(clips[motion],at); animator.speed=paused?0:1; SyncMotionAudio(); SyncMotionFace(at);
    }
    void SetHeight()
    {
        // Each character's dynamics follow its own height in metres, whoever is on the stand.
        dynamics.SetPlayback(paused,height*standard,secondHeight*secondStandard);
        Figure.transform.localScale = new float3(Size,Size,Size);
        values["height"].text = ((int)MathF.Round(Size*100)) + " см";
        kaguneParticles.SetState(kaguneChoice==2,Dye("kaguneColor"),height*standard,paused);
    }
    void SetSoftness()
    {
        dynamics.SetSoftness(softBreast,softGlute);
        values["softBreastValue"].text=(int)MathF.Round(softBreast*100)+" %";
        values["softGluteValue"].text=(int)MathF.Round(softGlute*100)+" %";
        breastControl.SetValueWithoutNotify(softBreast);gluteControl.SetValueWithoutNotify(softGlute);
    }
    void Refresh()
    {
        SetSoftness();
        for (int i=0;i<garments.Length;i++)
            garments[i].SetActive(shapes.Garments[i].Bottom ? Array.IndexOf(bottomItems,i)==bottom
                                                            : Array.IndexOf(topItems,i)==top);
        dynamics.Dress();
        var tint = palette switch { 1=>new Color(1.25f,.65f,.46f,1), 2=>new Color(.39f,.43f,.48f,1), _=>Color.white };
        for (int i=0;i<garments.Length;i++)
            foreach(var r in garments[i].GetComponentsInChildren<SkinnedMeshRenderer>(true))
                r.color=tint*Dye(shapes.Garments[i].dye);
        for (int i=0; i<hairMeshes.Length; i++)
        {
            hairMeshes[i].SetActive(i==hairstyle);
            hairMeshes[i].GetComponent<SkinnedMeshRenderer>()!.color=Dye("hairColor");
        }
        bra.SetActive(BraShown);
        briefs.SetActive(BriefsShown);
        foreach(var piece in new[]{bra,briefs})
            foreach(var r in piece.GetComponentsInChildren<SkinnedMeshRenderer>(true))
                // Strap frames keep their metal colour whatever the underwear is dyed.
                if(shapes.Materials[MaterialIndex(r.material)]!="Бельё • фурнитура") r.color=tint*Dye("underwearColor");
        ShapeBriefs();
        PressUnderwear();
        stockings.Show(hosiery==1,Dye("stockingColor"));
        stockingChoice.Show(hosiery);
        var stockingDisplay=hosiery==1?DisplayStyle.Flex:DisplayStyle.None;
        colorRows[Array.IndexOf(dyeNames,"stockingColor")].style.display=stockingDisplay;
        stockingTools.style.display=stockingDisplay;
        mendButton.SetEnabled(stockings.Tears>0);
        hintText.text=(hosiery==1?"Тяните чулок — порвать  ·  мимо — поворот":"Тяните модель — поворот")
            +"  ·  колесо — масштаб  ·  при увеличении тяните вверх и вниз";
        var skinTint=Dye("skin")*(tone switch {1=>new Color(.83f,.61f,.48f,1),2=>new Color(.43f,.25f,.19f,1),_=>Color.white});
        foreach(var (r,index,_) in skin)
        {
            r.color=shapes.IsSkinMaterial[index] ? skinTint : shapes.Materials[index] switch {
                "Mauve eyes"=>Dye("eyes"),"Brow and lash color"=>Dye("brows"),"Rose glaze - nail beds"=>Dye("nails"),
                _=>Color.white};
        }
        garmentSliders.Show(Outfit());
        toneChoice.Show(tone); hairChoice.Show(hairstyle); shadingChoice.Show(shading);
        topChoice.Show(top); bottomChoice.Show(bottom); underwearChoice.Show(underwear); paletteChoice.Show(palette);
        for(int i=0;i<dyes.Length;i++)
        {
            foreach(var (button,rgb) in dyeButtons[i]) button.EnableInClassList("selected",Rgb(dyes[i])==rgb);
            // Only the garments being worn offer their colour.
            if(i<garments.Length) colorRows[i].style.display=garments[i].activeSelf?DisplayStyle.Flex:DisplayStyle.None;
        }
        values["motion"].text=motions[motion];
        CoverSkin();
        RefreshFigure(skinTint);
        RefreshKagune();
        heightControl.SetValueWithoutNotify(Height); SetHeight();
        pauseButton.text=paused?"Продолжить":"Пауза"; viewChoice.Show(view); Frame();
        ShowSaveState();
    }
    // Skin under the clothes is not drawn, so it cannot come through the cloth in any pose.
    void CoverSkin()
    {
        var worn=Outfit();
        stockings.SetWorn(worn);
        foreach(var (r,index,_) in skin)
        {
            bool covered=false;
            foreach(string item in shapes.CoveredBy[index]) covered|=Array.IndexOf(worn,item)>=0;
            r.enabled=!covered;
        }
    }
    void RotateStand()
    {
        angle%=360f;
        // Fitting dais is a plain untextured cylinder: rotating a rigid mesh every frame invalidates
        // ZEngine's real-time Radiance Cascades probes around the character and causes the light to flicker.
        Figure.transform.localEulerAngles=new float3(0,180+angle,0);
    }
    const float BaseFov = 30f, CameraPitch = 6f;
    // Half the visible height in metres at the character plane (`z = 0`) before zoom.
    float BaseHalfHeight()
    {
        float grow=Math.Max(1,Height)*Standard;
        float fullSize=(motion==3 ? .82f : .64f)*grow;
        float detailSize=view switch {1=>.16f,3=>.30f,_=>.38f};
        return view==0 ? fullSize : detailSize*Size;
    }
    void Frame()
    {
        if (companionMode) { FrameCompanion(); return; }
        RotateStand();
        var cam = cameraObject.GetComponent<Camera>()!;
        float grow=Math.Max(1,Height)*Standard;
        // The full figure stands above the toolbar. Sizes and centres are in model units.
        float fullCenter=(motion==3 ? .60f : .47f)*grow;
        float detailCenter=view switch {1=>Second ? .928f : .89f,3=>.23f,_=>Second ? .69f : .67f};
        float baseHalf=BaseHalfHeight(), half=baseHalf/zoom;
        float distance=baseHalf/MathF.Tan(BaseFov*math.TORADIANS*.5f);
        cam.orthographic=false;
        // Zoom narrows the field of view rather than moving into the character, so close-ups never clip the face.
        cam.fieldOfView=2f*MathF.Atan(half/distance)*math.TODEGREES;
        // A close-up reaches the top of the screen, where the hint would lie over the model.
        hint.style.display=view==0 && zoom<=1 ? DisplayStyle.Flex : DisplayStyle.None;
        // The model stands in the middle of the room left free by the inspector.
        float offset=InspectorWidth*half/InterfaceHeight();
        float center=(view==0?fullCenter:detailCenter*Size)+pan;
        float pitch=CameraPitch*math.TORADIANS;
        cameraObject.transform.position=new float3(-offset,center+distance*MathF.Sin(pitch),-distance*MathF.Cos(pitch));
    }
    // Height of the screen in the units of the interface, which scales with the screen size.
    static float InterfaceHeight()
    {
        float width=Math.Max(1,Screen.width), tall=Math.Max(1,Screen.height);
        return tall/MathF.Sqrt(width/ReferenceWidth*(tall/ReferenceHeight));
    }
    // Zooms keeping the point under the pointer in place; `from` is its height as a share of the screen from the top.
    void Zoom(float factor,float from)
    {
        float before=BaseHalfHeight()/zoom, next=Math.Clamp(zoom*factor,1,5);
        float after=before*zoom/next;
        pan=next<=1 ? 0 : Math.Clamp(pan+(.5f-from)*2*(before-after),-.75f*Size,.75f*Size);
        zoom=next;
        Frame();
    }
    void Update()
    {
        // The time of the game stands still on pause (CharacterDynamics), so the interface runs on its own.
        if (cameraObject==null || confirmLoad==null) return;
        if (companionMode)
        {
            TickCompanion();
            if (companionNative) return;
        }
        else if (Input.GetKeyDown(KeyCode.F9))
        {
            SetCompanionMode(true);
            return;
        }
        confirmLoad.Tick(Time.unscaledDeltaTime);
        TickHistoryAndSlots();
        bool control=Input.GetKey(KeyCode.LeftControl)||Input.GetKey(KeyCode.RightControl);
        if(!companionMode && control && Input.GetKeyDown(KeyCode.S))SaveActiveSlot();
        float dir=(Input.GetKey(KeyCode.RightArrow)?1:0)-(Input.GetKey(KeyCode.LeftArrow)?1:0);
        float rotation=dir*Time.unscaledDeltaTime*75;
        if(draggingStand){
            if(Input.GetMouseButton(0)){
                float x=Input.mousePosition.x, y=Input.mousePosition.y;
                rotation-=(x-lastPointerX)*360f/Math.Max(1,Screen.width);
                if(zoom>1 && y!=lastPointerY){
                    float size=BaseHalfHeight()/zoom;
                    pan=Math.Clamp(pan-(y-lastPointerY)*2*size/Math.Max(1,Screen.height),-.75f*Size,.75f*Size);
                    Frame();
                }
                lastPointerX=x;lastPointerY=y;
            } else draggingStand=false;
        }
        if(rotation!=0){angle+=rotation;RotateStand();}
    }
    Ray PointerRay() => cameraObject.GetComponent<Camera>()!.ScreenPointToRay(Input.mousePosition);
    // The stockings follow the bones, so they are moved after the animation of the frame.
    void FollowStockings()
    {
        if(stockings==null || skinPress==null) return;
        skinPress.Tick();
        if(pulling)
        {
            if(Input.GetMouseButton(0)){var ray=PointerRay();stockings.Drag(ray.origin,ray.direction);}
            else EndPull();
        }
        stockings.Tick(Time.unscaledDeltaTime);
        if(!pulling) return;
        if(stockings.Torn && !pullTorn){pullTorn=true;mendButton.SetEnabled(true);}
        values["status"].text=stockings.Torn ? "Чулок порван — тяните дальше" : $"Чулок тянется · {(int)MathF.Round(stockings.Strain*100)} %";
    }
    void EndPull()
    {
        pulling=false;stockings.Release();
        values["status"].text=pullTorn ? "Чулок порван" : "";
        ShowSaveState();
        if(pullTorn) CommitHistory(label:"Порван чулок");
    }
    // Identifier of the garment a switch stands on, empty for "none".
    string Chosen(int[] items,int position) => position<items.Length ? shapes.Garments[items[position]].id : "";
    int Position(int[] items,string id)
    {
        int found=Array.FindIndex(items,i=>shapes.Garments[i].id==id);
        return found<0 ? items.Length : found;
    }
}
