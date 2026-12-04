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
    readonly string[] clips = { "Idle", "Walk", "Squat", "Jump", "Sprint", "Wave", "Grip", "HeadTurn" };
    readonly string[] motions = { "Стойка", "Шаг", "Присед", "Прыжок", "Спринт", "Взмах рукой", "Поворот", "Повороты головы" };
    // Indices of the garments of each switch; the position after the last one means "none".
    int[] topItems = Array.Empty<int>(), bottomItems = Array.Empty<int>();
    string[] tops = Array.Empty<string>(), bottoms = Array.Empty<string>();
    // The looks saved before garments had identifiers stored positions in these lists.
    static readonly string[] formerTops = { "Tee", "Shirt" }, formerBottoms = { "Shorts", "Jeans" };
    readonly string[] underwearOptions = { "Комплект", "Только трусы", "Без белья" };
    readonly string[] stockingOptions = { "Без чулок", "Чулки" };
    readonly string[] palettes = { "Оригинал", "Терракота", "Графит" };
    readonly string[] skinTones = { "Исходный", "Тёплый", "Тёмный" };
    readonly string[] views = { "Весь рост", "Лицо", "Одежда", "Ноги" };
    static readonly string[] tabNames = { "Образ", "Одежда" };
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
        gameObject.AddComponent<LateStep>().Step=()=>{folds.Tick();dynamics.Tick();FollowStockings();FollowFigure();FollowKagune();};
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
        ChoiceGroup Choice(string container,string[] options,Action<int> set) =>
            new(root,container,options,i=>{ set(i); Refresh(); });
        garmentSliders=new GarmentSliders(root,shapes,Adjust);
        garmentSliders.Sync();
        toneChoice=Choice("toneChoices",skinTones,i=>tone=i);
        hairChoice=Choice("hairChoices",hairLabels,i=>hairstyle=i);
        topChoice=Choice("topChoices",tops,i=>top=i);
        bottomChoice=Choice("bottomChoices",bottoms,i=>bottom=i);
        underwearChoice=Choice("underwearChoices",underwearOptions,i=>{
            underwear=i;
            values["status"].text=i<2 && !BraShown && !BriefsShown ? "Бельё видно без верха и низа" : "";
        });
        paletteChoice=Choice("paletteChoices",palettes,i=>palette=i);
        stockingChoice=Choice("stockingChoices",stockingOptions,i=>{pulling=false;hosiery=i;});
        stockingTools=root.Q<VisualElement>("stockingTools")!;
        mendButton=root.Q<Button>("mend")!;
        hintText=root.Q<Label>("hint")!;
        Hook("mend",()=>{pulling=false;stockings.Mend();Refresh();values["status"].text="Чулки целые";});
        viewChoice=Choice("viewChoices",views,i=>{view=i;zoom=1;pan=0;});
        pages=new[]{"pageLook","pageWardrobe"}.Select(n=>root.Q<VisualElement>(n)!).ToArray();
        tabs=new ChoiceGroup(root,"tabs",tabNames,ShowTab);
        void Cycle(string id, string[] options, Func<int> get, Action<int> set)
        {
            void Step(int delta) { set((get()+options.Length+delta)%options.Length); Refresh(); }
            Hook(id+"Prev",()=>Step(-1)); Hook(id+"Next",()=>Step(1));
        }
        Cycle("motion",motions,()=>motion,i=>{motion=i; Play();});
        // The empty room around the toolbar still turns the model.
        foreach(string bar in new[]{"viewbar","hintbar"}) root.Q<VisualElement>(bar)!.pickingMode=PickingMode.Ignore;
        root.Q<VisualElement>("hintbar")!.Q<Label>()!.pickingMode=PickingMode.Ignore;
        var surface=root.Q<VisualElement>("turntableSurface")!;
        surface.RegisterCallback<PointerDownEvent>(e=>{
            if(e.button!=0) return;
            lastPointerX=Input.mousePosition.x;
            lastPointerY=Input.mousePosition.y;
            // A press on a stocking takes hold of it, anywhere else turns the stand.
            if(hosiery==1)
            {
                var ray=PointerRay();
                if(stockings.Grab(ray.origin,ray.direction)){pulling=true;pullTorn=false;return;}
            }
            draggingStand=true;
        });
        surface.RegisterCallback<WheelEvent>(e=>{
            if(e.delta.y!=0) Zoom(e.delta.y<0 ? 1.15f : 1/1.15f, e.position.y/InterfaceHeight());
        });
        pauseButton=root.Q<Button>("pause")!;
        Hook("pause",()=>{paused=!paused; animator.speed=paused?0:1; Refresh();});
        Hook("resetView",()=>{angle=-14;zoom=1;pan=0;Frame();});
        Hook("save",Save);
        confirmLoad=new ConfirmButton(loadButton,"Заменить образ?",()=>Look()!=savedLook,Load);
        heightControl=root.Q<Slider>("heightSlider")!;
        heightControl.lowValue=.85f; heightControl.highValue=1.15f;
        heightControl.RegisterValueChangedCallback<float>(e=>{ChangeHeight(e.newValue); SetHeight(); Frame(); ShowSaveState();});
        values["softBreastValue"]=root.Q<Label>("softBreastValue")!;
        values["softGluteValue"]=root.Q<Label>("softGluteValue")!;
        breastControl=root.Q<Slider>("softBreast")!;gluteControl=root.Q<Slider>("softGlute")!;
        breastControl.RegisterValueChangedCallback<float>(e=>{softBreast=e.newValue;SetSoftness();ShowSaveState();});
        gluteControl.RegisterValueChangedCallback<float>(e=>{softGlute=e.newValue;SetSoftness();ShowSaveState();});
        interfaceRoot=root;
        SetUpFigures(root);
        SetUpShading(root);
        // After the shading and the body shapes, which collect the renderers of the model.
        SetUpKagune(root);
        shapeRenderer.ApplyAll();
        savedLook=Look();
        Play(); Refresh(); ShowTab(0);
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
    }
    static int Rgb(Color color) { Color32 c=color; return (c.r<<16)|(c.g<<8)|c.b; }
    // Everything that belongs to the look itself; the camera, the pose and the motion do not count.
    string Look() => string.Join("|",
        new[]{top,bottom,palette,tone,underwear,hairstyle,hosiery,(int)MathF.Round(height*1000),
                (int)MathF.Round(softBreast*1000),(int)MathF.Round(softGlute*1000),shading,figure,secondTop,secondBottom,secondUnderwear,(int)MathF.Round(secondHeight*1000),kaguneChoice}
            .Concat(shapes.Adjustments.Select(n=>(int)MathF.Round(shapes.Value(n)*1000)))
            .Concat(dyes.Select(Rgb))) + "|" + stockings.Save();
    void ShowSaveState()
    {
        dirtyLabel.text=Look()!=savedLook ? "Есть несохранённые изменения" : "";
        loadButton.SetEnabled(PlayerPrefs.GetString(Pref+"look","").Length>0);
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
    void OnDestroy() => dynamics?.Dispose();
    void Play(float at=0) { dynamics.Reset(); animator.Play(clips[motion],at); animator.speed=paused?0:1; }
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
        confirmLoad.Tick(Time.unscaledDeltaTime);
        bool control=Input.GetKey(KeyCode.LeftControl)||Input.GetKey(KeyCode.RightControl);
        if(control && Input.GetKeyDown(KeyCode.S))Save();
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
    }
    // PlayerPrefs.GetString has a 1024-byte native reply buffer in this SDK.
    // Keep the entire look in the same preference save, including large fields.
    static void StoreText(string name,string text)
    {
        string key=Pref+name;
        var bytes=System.Text.Encoding.UTF8.GetBytes(text);
        int previous=PlayerPrefs.GetInt(key+".chunks",0),count=0;
        if(bytes.Length<=900)PlayerPrefs.SetString(key,text);
        else
        {
            string encoded=Convert.ToBase64String(bytes);
            count=(encoded.Length+899)/900;
            for(int i=0;i<count;i++)PlayerPrefs.SetString(key+"."+i,encoded.Substring(900*i,Math.Min(900,encoded.Length-900*i)));
            PlayerPrefs.SetString(key,"");
        }
        PlayerPrefs.SetInt(key+".chunks",count);
        for(int i=count;i<Math.Min(previous,256);i++)PlayerPrefs.DeleteKey(key+"."+i);
    }

    static string ReadText(string name)
    {
        string key=Pref+name;int count=PlayerPrefs.GetInt(key+".chunks",0);
        if(count==0)return PlayerPrefs.GetString(key,"");
        if(count<0 || count>256)return "";
        var encoded=new System.Text.StringBuilder(count*900);
        for(int i=0;i<count;i++)encoded.Append(PlayerPrefs.GetString(key+"."+i,""));
        try{return System.Text.Encoding.UTF8.GetString(Convert.FromBase64String(encoded.ToString()));}
        catch(FormatException){return "";}
    }

    void Save()
    {
        int[] settings={AdjustedLook,top,bottom,palette,tone,motion,view};
        PlayerPrefs.SetString(Pref+"hair",hairstyle<hairMeshes.Length ? hairMeshes[hairstyle].name : "");
        StoreText("shapes",shapes.Save());
        PlayerPrefs.SetString(Pref+"look",string.Join(",",settings));
        PlayerPrefs.SetString(Pref+"outfit",Chosen(topItems,top)+","+Chosen(bottomItems,bottom));
        PlayerPrefs.SetFloat(Pref+"height",height); PlayerPrefs.SetFloat(Pref+"angle",angle);
        PlayerPrefs.SetFloat(Pref+"softBreast",softBreast); PlayerPrefs.SetFloat(Pref+"softGlute",softGlute);
        PlayerPrefs.SetInt(Pref+"underwear",underwear);
        PlayerPrefs.SetInt(Pref+"stockings",hosiery);
        StoreText("tears",stockings.Save());
        SaveFigure();
        SaveKagune();
        PlayerPrefs.SetInt(Pref+"shading",shading);
        for(int i=0;i<dyes.Length;i++) {
            Color32 c=dyes[i]; PlayerPrefs.SetInt(Pref+dyeNames[i],(c.r<<16)|(c.g<<8)|c.b);
        }
        PlayerPrefs.Save(); values["status"].text="Образ сохранён";
        savedLook=Look();ShowSaveState();
    }
    // The first number of a saved look named its silhouette while the body could be shaped. Only the fourth,
    // «Свой», had slider values of its own, those of the clothes among them; it is the one written now.
    const int AdjustedLook=3;
    // Identifier of the garment a switch stands on, empty for "none".
    string Chosen(int[] items,int position) => position<items.Length ? shapes.Garments[items[position]].id : "";
    int Position(int[] items,string id)
    {
        int found=Array.FindIndex(items,i=>shapes.Garments[i].id==id);
        return found<0 ? items.Length : found;
    }
    static string Former(string[] list,int position) => position<list.Length ? list[position] : "";
    void Load()
    {
        var parts=PlayerPrefs.GetString(Pref+"look","").Split(',');
        int[] limits={AdjustedLook+1,tops.Length,bottoms.Length,palettes.Length,skinTones.Length,motions.Length,views.Length};
        var result=new int[limits.Length];
        if(parts.Length!=result.Length){values["status"].text="Нет сохранённого образа"; return;}
        for(int i=0;i<result.Length;i++)
            if(!int.TryParse(parts[i],out result[i])||result[i]<0||result[i]>=limits[i]){
                values["status"].text="Не удалось прочитать образ"; return;
            }
        var outfit=PlayerPrefs.GetString(Pref+"outfit","").Split(',');
        string savedTop=outfit.Length==2 ? outfit[0] : Former(formerTops,result[1]);
        string savedBottom=outfit.Length==2 ? outfit[1] : Former(formerBottoms,result[2]);
        result[1]=Position(topItems,savedTop);result[2]=Position(bottomItems,savedBottom);
        shapes.Restore(result[0]==AdjustedLook ? ReadText("shapes") : "");
        shapeRenderer.ApplyAll();
        (top,bottom,palette,tone,motion,view)=(result[1],result[2],result[3],result[4],result[5],result[6]);
        height=Math.Clamp(PlayerPrefs.GetFloat(Pref+"height",1),.85f,1.15f);
        // Looks saved before the springs could be set get the defaults.
        softBreast=Math.Clamp(PlayerPrefs.GetFloat(Pref+"softBreast",DefaultBreast),0,1);
        softGlute=Math.Clamp(PlayerPrefs.GetFloat(Pref+"softGlute",DefaultGlute),0,1);
        // Looks saved before hair was introduced have a bare head.
        string savedHair=PlayerPrefs.GetString(Pref+"hair","");
        int hairIndex=Array.FindIndex(hairMeshes,o=>o.name==savedHair);
        hairstyle=hairIndex<0 ? hairMeshes.Length : hairIndex;
        // Looks saved before underwear was introduced get the full set.
        underwear=Math.Clamp(PlayerPrefs.GetInt(Pref+"underwear",0),0,underwearOptions.Length-1);
        // Looks saved before stockings were introduced go without them.
        pulling=false;
        hosiery=Math.Clamp(PlayerPrefs.GetInt(Pref+"stockings",0),0,stockingOptions.Length-1);
        stockings.Restore(ReadText("tears"));
        for(int i=0;i<dyes.Length;i++) {
            dyes[i]=FromRgb(PlayerPrefs.GetInt(Pref+dyeNames[i],DefaultRgb(dyeNames[i])));
            swatches[i].SetValueWithoutNotify(dyes[i]);
        }
        LoadFigure();
        LoadKagune();
        // Looks saved before there was a cel shaded one are realistic.
        ChooseShading(Math.Clamp(PlayerPrefs.GetInt(Pref+"shading",0),0,shadings.Length-1));
        angle=PlayerPrefs.GetFloat(Pref+"angle",-9); zoom=1; pan=0; Play(); Refresh(); garmentSliders.Sync(); values["status"].text="Образ восстановлен";
        savedLook=Look();ShowSaveState();
    }
}
